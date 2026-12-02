import test from 'node:test';
import assert from 'node:assert/strict';
import {runInNewContext} from 'node:vm';
import {readFileSync} from 'node:fs';
import {createRealRoomState} from '../src/real-room-state.js';
import {createRealGameState} from '../src/real-game-state.js';

const appSource=readFileSync(new URL('../src/app.js',import.meta.url),'utf8').replace(/^import .*$/gm,'');
const account={id:'123e4567-e89b-12d3-a456-426614174001',username:'Alice',email:'alice@example.com'};
const roomId='22222222-2222-4222-8222-222222222222';
const gameId='11111111-1111-4111-8111-111111111111';
const lobbyRoom={id:roomId,room_code:'ABC234',host_account_id:account.id,state:'Lobby',members:[
 {account_id:account.id,username:'Alice',seat_index:0,is_ready:false,is_host:true}
]};
const playingRoom={id:roomId,room_code:'ABC234',host_account_id:account.id,state:'Playing',game_session_id:gameId,members:[
 {account_id:account.id,username:'Alice',seat_index:0,is_ready:true,is_host:true}
]};

function storage(){
 const data=new Map();
 return {getItem:key=>data.get(key)||null,setItem:(key,value)=>data.set(key,value),removeItem:key=>data.delete(key)};
}

async function boot({getCurrentRoom}){
 const root={innerHTML:'',addEventListener(){},querySelectorAll(){return[];},querySelector(){return null;}};
 const ctx={
  document:{querySelector:()=>root,visibilityState:'visible',addEventListener(){}},
  window:{sessionStorage:storage(),addEventListener(){}},
  gateway:{snapshot:()=>({account:null,room:null,game:null,connection:'disconnected'}),send:async()=>({status:'Accepted'})},
  assertCompatible:value=>value,formatRemaining:()=>'-',
  passwordsMatch:(left,right)=>left===right,passwordConfirmationFeedback:()=>'',
  resendSecondsRemaining:()=>0,VERIFICATION_COOLDOWN_MS:60000,
  createAuthApi:()=>({getMe:async()=>account,logout:async()=>null}),
  createHubSessionKeepalive:()=>({start(){},stop(){},ping:async()=>true}),
  createRoomApi:()=>({getCurrentRoom}),
  createRoomSocket:()=>({connect(){return true;},close(){}}),
  createGameApi:()=>({}),
  createGameSocket:()=>({connect(){return true;},close(){}}),
  createRealRoomState,createRealGameState,
  realGameMarkup:()=>'GAME',timeText:()=>'00:00',abilityPickComplete:()=>false,
  cardAbility:()=>null,
  setTimeout:()=>1,clearTimeout(){},setInterval(){return 1;},clearInterval(){},
  FormData:class{constructor(){this.fields={};}*[Symbol.iterator](){yield*[];}}
 };
 runInNewContext(appSource+'\n;globalThis.__returnToRoomAfterGame=returnToRoomAfterGame;'+
  'globalThis.__setScreen=value=>{screen=value;};'+
  'globalThis.__realRooms=realRooms;globalThis.__realGames=realGames;'+
  'globalThis.__getUi=()=>({screen,notice});',ctx);
 for(let i=0;i<8;i++)await new Promise(resolve=>setImmediate(resolve));
 const frames=[];
 let content='';
 Object.defineProperty(root,'innerHTML',{
  configurable:true,
  get:()=>content,
  set(value){content=String(value);frames.push(content);}
 });
 const prime=resultState=>{
  ctx.__realRooms.state.roomId=roomId;
  ctx.__realRooms.state.view=playingRoom;
  ctx.__realRooms.state.currentConfirmed=true;
  ctx.__realGames.state.result={state:resultState,players:[]};
  ctx.__setScreen('real-game');
 };
 return {
  root,frames,prime,
  html:()=>content,
  returnToRoom:()=>ctx.__returnToRoomAfterGame(),
  ui:()=>ctx.__getUi()
 };
}
async function flush(){for(let i=0;i<8;i++)await new Promise(resolve=>setImmediate(resolve));}
// Frames rendered while GET /rooms/current is still in flight.
function assertCalmFrames(frames){
 assert.ok(frames.length>=1);
 for(const html of frames){
  assert.match(html,/正在返回房间/);
  assert.doesNotMatch(html,/ROOM STATUS|ROOM ACCESS/);
  assert.doesNotMatch(html,/无法确认当前房间|正在确认当前房间|房间信息暂不可用/);
  assert.doesNotMatch(html,/游戏已开始/);
 }
}

test('Returning to the Room after a completed game keeps one inline status until the Room arrives',async()=>{
 let calls=0,release;
 const app=await boot({getCurrentRoom:async()=>{
  calls++;
  if(calls===1)return null; // Session bootstrap: no Room on the account.
  return new Promise(resolve=>{release=()=>resolve(lobbyRoom);});
 }});
 await flush();
 app.prime('Completed');
 const pending=app.returnToRoom();
 await flush();
 assertCalmFrames(app.frames);
 release();
 await pending;
 assert.equal(app.ui().screen,'real-account');
 const html=app.html();
 assert.doesNotMatch(html,/正在返回房间/);
 assert.match(html,/ABC234/);
 assert.match(html,/成员与座位/);
 assert.match(html,new RegExp('data-room-member="'+account.id+'"'));
});

test('A failed return surfaces the actionable error panel instead of the calm status',async()=>{
 let calls=0;
 const app=await boot({getCurrentRoom:async()=>{
  calls++;
  if(calls===1)return null;
  throw Object.assign(Error('网络异常，暂时无法获取房间信息。'),{status:0,code:'NETWORK_ERROR'});
 }});
 await flush();
 app.prime('Completed');
 await app.returnToRoom();
 const html=app.html();
 assert.doesNotMatch(html,/正在返回房间/);
 assert.match(html,/无法确认当前房间/);
 assert.match(html,/data-action="realRoomRecheck"/);
 const pendingFrames=app.frames.filter(f=>/正在返回房间/.test(f));
 assert.ok(pendingFrames.length>=1,'the calm status appears before the failure');
});

test('Aborted games keep their notice when the return lands back in the Lobby',async()=>{
 let calls=0;
 const app=await boot({getCurrentRoom:async()=>{
  calls++;
  if(calls===1)return null;
  return lobbyRoom;
 }});
 await flush();
 app.prime('Aborted');
 await app.returnToRoom();
 assert.equal(app.ui().screen,'real-account');
 assert.match(app.ui().notice,/对局已被房主中止，已回到房间大厅/);
 const html=app.html();
 assert.match(html,/ABC234/);
 assert.doesNotMatch(html,/正在返回房间/);
});
