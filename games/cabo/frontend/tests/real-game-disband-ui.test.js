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

function storage(){
 const data=new Map();
 return {getItem:key=>data.get(key)||null,setItem:(key,value)=>data.set(key,value),removeItem:key=>data.delete(key)};
}

async function boot(){
 const disbandCalls=[];
 let disbandImpl=async()=>{};
 const roomApi={
  getCurrentRoom:async()=>null,
  disbandRoom:async id=>{disbandCalls.push(id);return disbandImpl();}
 };
 const root={
  innerHTML:'',
  addEventListener(){},
  querySelectorAll(){return[];},
  querySelector(){return null;}
 };
 const ctx={
  document:{querySelector:()=>root,visibilityState:'visible',addEventListener(){}},
  window:{sessionStorage:storage(),addEventListener(){}},
  gateway:{snapshot:()=>({account:null,room:null,game:null,connection:'disconnected'}),send:async()=>({status:'Accepted'})},
  assertCompatible:value=>value,formatRemaining:()=>'-',
  passwordsMatch:(left,right)=>left===right,passwordConfirmationFeedback:()=>'',
  resendSecondsRemaining:()=>0,VERIFICATION_COOLDOWN_MS:60000,
  createAuthApi:()=>({getMe:async()=>account,logout:async()=>null}),
  createHubSessionKeepalive:()=>({start(){},stop(){},ping:async()=>true}),
  createRoomApi:()=>roomApi,
  createRoomSocket:()=>({connect(){return true;},close(){}}),
  createGameApi:()=>({}),
  createGameSocket:()=>({connect(){return true;},close(){}}),
  createRealRoomState,createRealGameState,
  realGameMarkup:()=>'GAME',timeText:()=>'00:00',
  cardAbility:()=>null,
  setTimeout:()=>1,clearTimeout(){},setInterval(){return 1;},clearInterval(){},
  FormData:class{constructor(){this.fields={};}*[Symbol.iterator](){yield*[];}}
 };
 runInNewContext(appSource+'\n;globalThis.__disbandGameRoom=disbandGameRoom;'+
  'globalThis.__setScreen=value=>{screen=value;};'+
  'globalThis.__realRooms=realRooms;globalThis.__realGames=realGames;'+
  'globalThis.__getUi=()=>({screen,notice,roomId:realRooms.state.roomId,'+
  'view:realRooms.state.view,gameId:realGames.state.gameId});',ctx);
 for(let i=0;i<8;i++)await new Promise(resolve=>setImmediate(resolve));
 return {
  root,
  prime(){
   ctx.__realRooms.state.roomId=roomId;
   ctx.__realRooms.state.view={id:roomId,room_code:'ABC123',state:'Playing',
    host_account_id:account.id,game_session_id:gameId,members:[]};
   ctx.__realRooms.state.currentConfirmed=true;
   ctx.__realGames.state.gameId=gameId;
   ctx.__setScreen('real-game');
  },
  setDisbandImpl(fn){disbandImpl=fn;},
  disbandCalls:()=>disbandCalls,
  disband:()=>ctx.__disbandGameRoom(),
  ui:()=>ctx.__getUi()
 };
}

test('Host disband from the game clears the game and returns to the account home',async()=>{
 const app=await boot();
 app.prime();
 await app.disband();
 assert.deepEqual(app.disbandCalls(),[roomId],'the same Room endpoint is used during play');
 const ui=app.ui();
 assert.equal(ui.screen,'real-account');
 assert.equal(ui.roomId,null);
 assert.equal(ui.view,null);
 assert.equal(ui.gameId,null);
 assert.match(ui.notice,/房间已解散/);
});

test('A failed disband keeps the game on screen and explains the failure',async()=>{
 const app=await boot();
 app.prime();
 app.setDisbandImpl(async()=>{throw new Error('网络中断');});
 await app.disband();
 const ui=app.ui();
 assert.equal(ui.screen,'real-game');
 assert.equal(ui.roomId,roomId);
 assert.equal(ui.gameId,gameId);
 assert.equal(ui.notice,'✕ 解散房间失败：网络中断');
});
