import test from 'node:test';
import assert from 'node:assert/strict';
import {runInNewContext} from 'node:vm';
import {readFileSync} from 'node:fs';
import {createRealRoomState} from '../src/real-room-state.js';
import {createRealGameState} from '../src/real-game-state.js';

const appSource=readFileSync(new URL('../src/app.js',import.meta.url),'utf8').replace(/^import .*$/gm,'');
const id='123e4567-e89b-12d3-a456-426614174000';
const alice='123e4567-e89b-12d3-a456-426614174001';
const account={id:alice,username:'Alice',email:'alice@example.com'};
const other='123e4567-e89b-12d3-a456-426614174002';
function storage(){
 const data=new Map();
 return {getItem:key=>data.get(key)||null,setItem:(key,value)=>data.set(key,value),removeItem:key=>data.delete(key)};
}
async function boot({getCurrentRoom,roomApi={}}={}){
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
  createRoomApi:()=>({getCurrentRoom,...roomApi}),
  createRoomSocket:()=>({connect(){return true;},close(){}}),
  createGameApi:()=>({}),
  createGameSocket:()=>({connect(){return true;},close(){}}),
  createRealRoomState,createRealGameState,
  realGameMarkup:()=>'GAME',timeText:()=>'00:00',
  cardAbility:()=>null,
  setTimeout:()=>1,clearTimeout(){},setInterval(){return 1;},clearInterval(){},
  FormData:class{constructor(){this.fields={};}*[Symbol.iterator](){yield*[];}}
 };
 runInNewContext(appSource+'\n;globalThis.__testPanel=realRoomPanel;globalThis.__testConfirm=confirmRealRoom;',ctx);
 await flush();
 return {root,panel:()=>ctx.__testPanel(),confirmLeave:()=>ctx.__testConfirm('leave')};
}
async function flush(){for(let i=0;i<8;i++)await new Promise(resolve=>setImmediate(resolve));}

test('host UI follows host_account_id even when member is_host flags are stale',async()=>{
 const room={id,room_code:'ABC234',host_account_id:alice,state:'Lobby',members:[
  {account_id:alice,username:'Alice',seat_index:0,is_ready:false,is_host:false},
  {account_id:other,username:'Bob',seat_index:1,is_ready:true,is_host:true}
 ]};
 const ui=await boot({getCurrentRoom:async()=>room,roomApi:{getRoom:async()=>room}});
 const markup=ui.panel();
 assert.match(markup,/房主：Alice/);
 assert.ok(markup.includes('realRoomStart'),'host starts the game');
 assert.ok(!markup.includes('realRoomReady'),'host has no Ready action');
 assert.equal((markup.match(/class="gold-chip">房主/g)||[]).length,1,
  'exactly the host_account_id member carries the host badge');
});

test('Lobby host leave copy describes transfer instead of dissolving the room',async()=>{
 const room={id,room_code:'ABC234',host_account_id:alice,state:'Lobby',members:[
  {account_id:alice,username:'Alice',seat_index:0,is_ready:false,is_host:true},
  {account_id:other,username:'Bob',seat_index:1,is_ready:true,is_host:false}
 ]};
 const ui=await boot({getCurrentRoom:async()=>room,roomApi:{getRoom:async()=>room}});
 ui.confirmLeave();
 assert.match(ui.root.innerHTML,/房主将移交给最早加入的其他成员/);
 assert.ok(!ui.root.innerHTML.includes('离开将解散整个房间'));
});

test('a 409 Room restore no longer renders the old Room-vs-Game conflict guidance',async()=>{
 const ui=await boot({getCurrentRoom:async()=>{
  throw Object.assign(Error('房间状态冲突，请刷新房间信息。'),{status:409,code:'ROOM_OPERATION_CONFLICT'});
 }});
 const markup=ui.root.innerHTML;
 assert.ok(!markup.includes('房间与对局状态冲突'));
 assert.ok(!markup.includes('服务器仍将该账号保留在一个房间中'));
 assert.match(markup,/房间状态冲突，请刷新房间信息/);
});
