import test from 'node:test';
import assert from 'node:assert/strict';
import {createRealGameState} from '../src/real-game-state.js';
import {createRealRoomState} from '../src/real-room-state.js';

const game='11111111-1111-4111-8111-111111111111';
const room='22222222-2222-4222-8222-222222222222';
const me='33333333-3333-4333-8333-333333333333';
const bob='44444444-4444-4444-8444-444444444444';
const turn='55555555-5555-4555-8555-555555555555';
const far='2099-11-30T10:00:00Z';
const farDeadline='2099-11-30T10:01:00Z';
const storage=()=>{const entries=new Map();return {
 getItem:key=>entries.get(key)||null,
 setItem:(key,value)=>entries.set(key,value),
 removeItem:key=>entries.delete(key)
};};
const view={
 id:game,room_id:room,state:'Playing',phase:'PlayerTurn',viewer_account_id:me,
 players:[
  {account_id:me,username:'Alice',seat_index:0,hand_cards:[{position:0,face_up:false},{position:1,face_up:false}],
   initial_peek_completed:true,initial_peek_confirmed_positions:[]},
  {account_id:bob,username:'Bob',seat_index:1,hand_cards:[{position:0,face_up:false},{position:1,face_up:false}],
   initial_peek_completed:true,initial_peek_confirmed_positions:[]}
 ],
 draw_pile:{card_count:20},discard_pile:{card_count:1,top_card_value:5},
 active_turn:{id:turn,turn_number:1,acting_account_id:bob,started_at:far,deadline_at:farDeadline},
 active_ability:null,cabo_caller_account_id:null,final_turns_remaining_account_ids:[],
 initial_peek_deadline_at:null,server_time:far,schema_version:1,state_revision:4
};
const context={
 game_session_id:game,round_number:1,turn_id:turn,turn_number:1,account_id:bob,
 decision_type:'ChooseAction',main_card:null,legal_actions:['DrawFromDrawPile'],
 replace_targets:[],replace_placement:null,ability_targets:null,ability_reveal:null,
 deadline_at:farDeadline,server_time:far,state_revision:4,schema_version:1
};
const resultAborted={
 game_session_id:game,state:'Aborted',completed_at:far,active_round_number:null,
 latest_completed_round:null,previous_rounds:[],
 players:[
  {account_id:me,username:'Alice',seat_index:0,game_total:10,score_reset_used:false},
  {account_id:bob,username:'Bob',seat_index:1,game_total:8,score_reset_used:false}
 ],winner_account_ids:[],server_time:far
};
const resultPlaying={...resultAborted,state:'Playing',completed_at:null,active_round_number:1};
const resultCompleted={...resultAborted,state:'Completed',winner_account_ids:[me]};
const flush=async()=>{for(let i=0;i<12;i++)await new Promise(resolve=>setImmediate(resolve));};

function harness({result=resultAborted,getGame=async()=>view}={}){
 const logs={game:0,context:0,result:0,aborted:0,forced:0,sockets:0,timers:[]};
 let handlers=null;
 const api={
  async getGame(){logs.game++;return getGame();},
  async getDecisionContext(){logs.context++;return context;},
  async getCurrentActionPrivateView(){throw Object.assign(Error('none'),{status:404});},
  async getAbilityReveal(){throw Object.assign(Error('none'),{status:404});},
  async getResult(){logs.result++;return result;}
 };
 const games=createRealGameState({
  api,storage:storage(),getAccountId:()=>me,
  createSocket:options=>{handlers=options;return {connect(){logs.sockets++;return true;},close(){}};},
  onAborted:()=>{logs.aborted++;},
  onForcedClose:()=>{logs.forced++;},
  setTimeoutFn:(fn,ms)=>{const timer={fn,ms,cleared:false};logs.timers.push(timer);return timer;},
  clearTimeoutFn:timer=>{if(timer)timer.cleared=true;},
  setIntervalFn:()=>1,clearIntervalFn:()=>{}
 });
 return {games,logs,changed:()=>handlers.onChanged(game),closed:code=>handlers.onClosed(game,code)};
}

test('game.changed settles an ended game through GameResult (via the 409 view path)',async()=>{
 let gameReads=0;
 const {games,logs,changed}=harness({
  getGame:async()=>{gameReads++;if(gameReads>=2)throw Object.assign(Error('conflict'),{status:409});return view;}
 });
 assert.equal(await games.enter(game,room),true);
 changed();
 await flush();
 assert.equal(games.state.terminal,true);
 assert.equal(games.state.result.state,'Aborted');
 assert.equal(games.state.view,null);
 assert.equal(logs.result,1);
 assert.equal(logs.game,2,'one changed event costs a single GameView read before the result');
 assert.equal(logs.aborted,1);
 assert.equal(logs.forced,0);
});

test('game.changed refreshes the GameView without a GameResult read while the game is live',async()=>{
 const {games,logs,changed}=harness({result:resultPlaying});
 await games.enter(game,room);
 logs.result=0;
 changed();
 await flush();
 assert.equal(games.state.terminal,false);
 assert.equal(games.state.view.id,game);
 assert.equal(logs.result,0,'a live view needs no GameResult read');
 assert.equal(logs.game,2,'initial GET plus the post-notification sync');
});

test('any GET /games 409 is treated as an ended game, not a state-conflict error',async()=>{
 const {games,logs}=harness({
  getGame:async()=>{throw Object.assign(Error('conflict'),{status:409,code:'UNLISTED_409'});},
  result:resultCompleted
 });
 assert.equal(await games.enter(game,room),true);
 assert.equal(games.state.terminal,true);
 assert.equal(games.state.result.state,'Completed');
 assert.equal(games.state.error,'');
 assert.equal(logs.result,1);
});

test('WS close 1008 settles an aborted game through GameResult without reconnecting',async()=>{
 const {games,logs,closed}=harness();
 assert.equal(await games.enter(game,room),true);
 closed(1008);
 await flush();
 assert.equal(games.state.terminal,true);
 assert.equal(games.state.result.state,'Aborted');
 assert.equal(logs.aborted,1);
 assert.equal(logs.forced,1);
 assert.equal(logs.timers.filter(timer=>!timer.cleared).length,0,'no reconnect or handshake timer remains');
});
test('WS close 1008 on a live game verifies authority and reconnects automatically',async()=>{
 const {games,logs,closed}=harness({result:resultPlaying});
 assert.equal(await games.enter(game,room),true);
 const connects=logs.sockets;
 closed(1008);
 await flush();
 assert.equal(games.state.terminal,false);
 assert.equal(logs.forced,1);
 assert.equal(games.state.error,'','a transient close must not leave a manual-sync error');
 const reconnect=logs.timers.filter(timer=>!timer.cleared).sort((a,b)=>a.ms-b.ms)[0];
 assert.ok(reconnect,'a reconnect timer must be scheduled');
 assert.equal(reconnect.ms,1000);
 reconnect.fn();
 await flush();
 assert.equal(logs.sockets,connects+1,'the live game socket is recreated');
 assert.equal(games.state.wsConnected,false,'OPEN, not construction, confirms the connection');
});

test('Lobby Room host UI follows host_account_id after room.changed',async()=>{
 const id='123e4567-e89b-12d3-a456-426614174000';
 const alice='123e4567-e89b-12d3-a456-426614174001';
 const carol='123e4567-e89b-12d3-a456-426614174003';
 const lobby={id,room_code:'ABC234',host_account_id:alice,state:'Lobby',members:[
  {account_id:alice,username:'Alice',seat_index:0,is_ready:false,is_host:true},
  {account_id:me,username:'Bob',seat_index:1,is_ready:true,is_host:false}
 ]};
 const transferred={...lobby,host_account_id:me,members:[
  {account_id:me,username:'Bob',seat_index:1,is_ready:true,is_host:true},
  {account_id:carol,username:'Carol',seat_index:2,is_ready:true,is_host:false}
 ]};
 let read=lobby,handlers=null;
 const rooms=createRealRoomState({
  api:{
   async getCurrentRoom(){return lobby;},
   async getRoom(){return read;}
  },
  storage:storage(),getAccountId:()=>me,
  createSocket:options=>{handlers=options;return {connect(){return true;},close(){}};}
 });
 assert.equal(await rooms.restore(),true);
 assert.equal(rooms.allowedMutation('start'),false,'the original Host is Alice');
 read=transferred;
 handlers.onChanged(id);
 await flush();
 assert.equal(rooms.state.view.host_account_id,me);
 assert.equal(rooms.allowedMutation('ready'),false);
 assert.equal(rooms.allowedMutation('start'),true);
 assert.equal(rooms.state.view.members.find(member=>member.account_id===carol).is_ready,true,
  'other members keep their Ready state from the authoritative view');
});
