import test from 'node:test';
import assert from 'node:assert/strict';
import {createRealGameState} from '../src/real-game-state.js';

const game='11111111-1111-4111-8111-111111111111';
const room='22222222-2222-4222-8222-222222222222';
const me='33333333-3333-4333-8333-333333333333';
const bob='44444444-4444-4444-8444-444444444444';
const turn='55555555-5555-4555-8555-555555555555';
const turn2='55555555-5555-4555-8555-555555555556';
const token='66666666-6666-4666-8666-666666666666';
const far='2099-11-30T10:00:00Z';
const farDeadline='2099-11-30T10:01:00Z';
const accepted={status:'Accepted',replayed:false,reason:null,draw_pile_result:null,discard_pile_result:null};
const storage=()=>{const entries=new Map();return {
 entries,getItem(key){return entries.get(key)??null;},
 setItem(key,value){entries.set(key,value);},removeItem(key){entries.delete(key);}
}};
function player(account_id,username,seat_index,hand){return {
 account_id,username,seat_index,hand_cards:hand,initial_peek_completed:true,
 initial_peek_confirmed_positions:[],next_round_ready:false
};}
function view(overrides={}){
 return {
  id:game,room_id:room,state:'Playing',phase:'PlayerTurn',viewer_account_id:me,
  players:[
   player(me,'Alice',0,[{position:0,face_up:false},{position:1,face_up:false}]),
   player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:false}])
  ],
  draw_pile:{card_count:20},discard_pile:{card_count:1,top_card_value:5},
  active_turn:{id:turn,turn_number:1,acting_account_id:me,started_at:far,deadline_at:farDeadline},
  active_ability:null,cabo_caller_account_id:null,final_turns_remaining_account_ids:[],
  initial_peek_deadline_at:null,server_time:far,schema_version:1,state_revision:4,
  ...overrides
 };
}
function context(overrides={}){
 return {
  game_session_id:game,round_number:1,turn_id:turn,turn_number:1,account_id:me,
  decision_type:'ChooseAction',main_card:null,
  legal_actions:['DrawFromDrawPile','TakeFromDiscardPile','CallCabo'],
  replace_targets:[{owner_account_id:me,position:0,face_up:false}],
  replace_placement:null,ability_targets:null,ability_reveal:null,
  deadline_at:farDeadline,server_time:far,state_revision:4,schema_version:1,
  ...overrides
 };
}
const mainContext=context({
 decision_type:'HandleMainCard',main_card:{source:'DrawPile'},
 legal_actions:['DiscardDrawPileCard','SingleCardReplace','MultiCardReplace'],
 replace_targets:[
  {owner_account_id:me,position:0,face_up:false},
  {owner_account_id:me,position:1,face_up:false}
 ]
});
const resultCompleted={
 game_session_id:game,state:'Completed',completed_at:far,active_round_number:null,
 latest_completed_round:null,previous_rounds:[],
 players:[
  {account_id:me,username:'Alice',seat_index:0,game_total:10,score_reset_used:false},
  {account_id:bob,username:'Bob',seat_index:1,game_total:18,score_reset_used:false}
 ],winner_account_ids:[me],server_time:far
};
const resultPlaying={
 ...resultCompleted,state:'Playing',completed_at:null,active_round_number:2,
 winner_account_ids:[],latest_completed_round:null
};
function harness({
 getGame=async()=>view(),getContext=async()=>context(),
 privateValue=9,privateError=null,reveal=null,result=resultCompleted,
 commandResponses={},getResult=async()=>result,getScoreboard=async()=>result,fakeTimers=false
}={}){
 const logs={game:0,context:0,private:0,reveal:0,result:0,scores:0,sockets:0,commands:[]};
 const api={
  async getGame(){logs.game++;return getGame();},
  async getDecisionContext(){logs.context++;return getContext();},
  async getCurrentActionPrivateView(){logs.private++;if(privateError)throw privateError;return {value:privateValue};},
  async getAbilityReveal(){logs.reveal++;if(!reveal)throw Object.assign(Error('no reveal'),{status:404});return reveal;},
  async getInitialPeekView(){return {game_session_id:game,account_id:me,deadline_at:farDeadline,
   server_time:far,revealed_cards:[],remaining_peek_count:2};},
  async getResult(){logs.result++;return getResult();},
  async getScoreboard(){logs.scores++;return getScoreboard();}
 };
 for(const name of ['initialPeek','completeInitialPeek','drawFromDrawPile','takeFromDiscardPile','discardDrawPileCard','singleCardReplace',
  'multiCardReplace','completeReplacePlacement','discardDrawPileCardWithAbility',
  'confirmAbilityTarget','endAbility','undoAbilityDiscard','callCabo','readyForNextRound']){
  api[name]=async(...args)=>{logs.commands.push([name,...args]);
   const response=commandResponses[name];
   if(response instanceof Error)throw response;
   return response||accepted;};
 }
 const sockets=[];
 const pending=[];
 let timerId=0;
 const timers=fakeTimers?{
  setTimeoutFn:(fn,delay)=>{pending.push({id:++timerId,fn,delay:delay??0});return timerId;},
  clearTimeoutFn:id=>{const index=pending.findIndex(timer=>timer.id===id);if(index>=0)pending.splice(index,1);},
  setIntervalFn:()=>0,clearIntervalFn:()=>{}
 }:{
  setTimeoutFn:()=>1,clearTimeoutFn:()=>{},setIntervalFn:()=>1,clearIntervalFn:()=>{}
 };
 const games=createRealGameState({
  api,storage:storage(),getAccountId:()=>me,
  createSocket:options=>{sockets.push(options);return {connect(){logs.sockets++;return true;},close(){}};},
  ...timers
 });
 const settle=async()=>{for(let tick=0;tick<4;tick++)await new Promise(resolve=>setImmediate(resolve));};
 const fire=async()=>{
  if(!pending.length)return false;
  pending.sort((a,b)=>a.delay-b.delay);
  const next=pending.shift();
  next.fn();
  await settle();
  return true;
 };
 return {games,logs,sockets,fire};
}

test('Enter syncs GameView then DecisionContext without inventing private values',async()=>{
 const {games,logs}=harness();
 assert.equal(await games.enter(game,room),true);
 assert.equal(games.state.view.id,game);
 assert.equal(games.state.context.decision_type,'ChooseAction');
 assert.equal(games.state.currentActionValue,null);
 assert.equal(logs.game,1);
 assert.equal(logs.context,1);
 assert.equal(logs.private,0);
});

test('An accepted draw refreshes authority and exposes the card only as a private value',async()=>{
 let currentContext=context();
 const {games,logs}=harness({
  getGame:async()=>view({state_revision:5}),
  getContext:async()=>currentContext,
  privateValue:9
 });
 await games.enter(game,room);
 currentContext=mainContext;
 logs.commands.length=0;
 assert.equal(await games.draw(),true);
 assert.equal(logs.commands.length,1);
 assert.equal(logs.commands[0][0],'drawFromDrawPile');
 assert.match(logs.commands[0][1],/^[0-9a-f-]{36}$/i);
 assert.equal(games.state.context.decision_type,'HandleMainCard');
 assert.equal(games.state.currentActionValue,9);
 assert.equal(games.state.command,null);
 assert.equal(logs.game,2);
 assert.equal(logs.private,1);
});

test('An embedded decision context needs no separate context request',async()=>{
 const {games,logs}=harness({
  getGame:async()=>view({schema_version:3,state_revision:5,decision_context:context()}),
  getContext:async()=>{throw Error('context must come from the view');}
 });
 assert.equal(await games.enter(game,room),true);
 assert.equal(games.state.context.decision_type,'ChooseAction');
 assert.equal(games.state.context.turn_id,turn);
 assert.equal(logs.context,0);
});

test('Duplicate game.changed revisions stop refreshing after the first apply',async()=>{
 const {games,logs,sockets}=harness({
  getGame:async()=>view({state_revision:5})
 });
 await games.enter(game,room);
 assert.equal(logs.game,1);
 sockets[0].onChanged(game,5);
 await new Promise(resolve=>setImmediate(resolve));
 sockets[0].onChanged(game,5);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.game,1,'revision 5 is already applied');
 sockets[0].onChanged(game,6);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.game,2,'a newer revision still refreshes');
});

test('A game.swapped notice is transient, deduplicated, and never state',async()=>{
 const {games,sockets,fire}=harness({fakeTimers:true});
 await games.enter(game,room);
 assert.equal(sockets.length,1);
 assert.equal(games.state.swapNotice,null);
 sockets[0].onSwapped(game,{actorAccountId:bob,ownPosition:1,otherOwnerAccountId:me,
  otherPosition:0,revision:9});
 assert.equal(games.state.swapNotice.actorAccountId,bob);
 assert.equal(games.state.swapNotice.ownPosition,1);
 assert.equal(games.state.swapNotice.otherPosition,0);
 // A redelivered event with the same revision must not restart the notice.
 sockets[0].onSwapped(game,{actorAccountId:bob,ownPosition:2,otherOwnerAccountId:me,
  otherPosition:1,revision:9});
 assert.equal(games.state.swapNotice.ownPosition,1);
 for(let tick=0;tick<30&&games.state.swapNotice;tick++){if(!(await fire()))break;}
 assert.equal(games.state.swapNotice,null,'the notice dismisses itself');
});

test('A command response revision already applied by game.changed skips the reread',async()=>{
 const responses={callCabo:{status:'Accepted',replayed:false,reason:null,state_revision:4}};
 const {games,logs}=harness({commandResponses:responses});
 await games.enter(game,room);
 const readsBefore=logs.game;
 assert.equal(await games.callCabo(),true);
 assert.equal(logs.game,readsBefore,'the accepted revision matches the applied view');
 assert.equal(games.state.command,null);
});

test('The accepted draw value is reused instead of rereading the private view',async()=>{
 let currentContext=context();
 const responses={drawFromDrawPile:{status:'Accepted',replayed:false,reason:null,
  draw_pile_result:{value:11}}};
 const {games,logs}=harness({
  getGame:async()=>view({state_revision:5}),
  getContext:async()=>currentContext,
  commandResponses:responses
 });
 await games.enter(game,room);
 currentContext=mainContext;
 logs.private=0;
 assert.equal(await games.draw(),true);
 assert.equal(games.state.context.decision_type,'HandleMainCard');
 assert.equal(games.state.currentActionValue,11);
 assert.equal(logs.private,0,'the command response already carried the value');
});

test('NotYetDetermined keeps the original request for retry and never auto-repeats',async()=>{
 const responses={drawFromDrawPile:{
  status:'NotYetDetermined',replayed:false,reason:null,
  draw_pile_result:null,discard_pile_result:null
 }};
 const {games,logs}=harness({
  getGame:async()=>view(),getContext:async()=>context(),commandResponses:responses
 });
 await games.enter(game,room);
 assert.equal(await games.draw(),false);
 assert.equal(games.state.outcomeUnknown,true);
 assert.equal(games.state.command.unknown,true);
 assert.equal(logs.commands.length,1);
 const requestId=logs.commands[0][1];
 assert.equal(logs.game,1,'uncertain write must not trigger an optimistic refresh');
 // A different action cannot start while the first outcome is unknown.
 assert.equal(await games.draw(),false);
 assert.equal(logs.commands.length,1);
 responses.drawFromDrawPile=accepted;
 assert.equal(await games.retry(),true);
 assert.equal(logs.commands.length,2);
 assert.equal(logs.commands[1][1],requestId);
 assert.equal(games.state.outcomeUnknown,false);
 assert.equal(games.state.command,null);
});

test('409 for an ended GameView silently loads GameResult and clears all table secrets',async()=>{
 const {games,logs}=harness({
  getGame:async()=>{throw Object.assign(Error('game ended'),{status:409,code:'GAME_ALREADY_ENDED'});},
  getContext:async()=>context(),result:resultCompleted
 });
 assert.equal(await games.enter(game,room),true);
 assert.equal(games.state.terminal,true);
 assert.equal(games.state.showResult,true);
 assert.equal(games.state.result.state,'Completed');
 assert.equal(games.state.view,null);
 assert.equal(games.state.context,null);
 assert.equal(games.state.currentActionValue,null);
 assert.equal(games.state.privateCards.size,0);
 assert.equal(logs.result,1);
});

test('A non-acting viewer never requests DecisionContext or commands',async()=>{
 let contextCalls=0;
 const {games,logs}=harness({
  getGame:async()=>view({active_turn:{id:turn,turn_number:1,acting_account_id:bob,
   started_at:far,deadline_at:farDeadline}}),
  getContext:async()=>{contextCalls++;return context();}
 });
 await games.enter(game,room);
 assert.equal(contextCalls,0);
 assert.equal(games.state.context,null);
 assert.equal(await games.draw(),false);
 assert.equal(logs.commands.length,0);
});

test('Replace selection is limited to server candidates and sends the multi positions',async()=>{
 let current=view();
 const {games,logs}=harness({
  getGame:async()=>current,
  getContext:async()=>mainContext,
  commandResponses:{multiCardReplace:accepted}
 });
 await games.enter(game,room);
 assert.equal(games.state.currentActionValue,9);
 assert.equal(games.toggleReplace(2),false);
 assert.equal(games.toggleReplace(0),true);
 assert.equal(games.toggleReplace(1),true);
 assert.deepEqual(games.state.replaceSelection,[0,1]);
 assert.equal(await games.replaceSelected(),true);
 assert.equal(logs.commands.at(-1)[0],'multiCardReplace');
 assert.deepEqual(logs.commands.at(-1)[3],[0,1]);
 assert.equal(games.state.replaceSelection.length,0);
});

test('Ability reveal is fetched only for Observe and cleared after ending the ability',async()=>{
 const observe=context({
  decision_type:'ObserveAbilityReveal',legal_actions:['EndAbility'],replace_targets:[],
  ability_reveal:{decision_token:token,ability_type:'Peek',
   target_owner_account_id:bob,target_position:0,ability_deadline_at:farDeadline}
 });
 let contextCalls=0;
 const {games,logs}=harness({
  getGame:async()=>view(),
  getContext:async()=>contextCalls++===0?observe:context(),
  reveal:{game_session_id:game,round_number:1,turn_id:turn,turn_number:1,account_id:me,
   ability_type:'Peek',target_owner_account_id:bob,target_position:0,value:12,
   reveal_deadline_at:farDeadline,server_time:far,state_revision:4}
 });
 await games.enter(game,room);
 assert.equal(games.state.abilityReveal.value,12);
 assert.equal(games.state.currentActionValue,null);
 assert.equal(await games.endAbility(),true);
 assert.equal(logs.commands.at(-1)[0],'endAbility');
 assert.equal(logs.commands.at(-1)[3],token);
 assert.equal(games.state.abilityReveal,null);
});

test('A 403 private view drops the drawn card instead of keeping it across turns',async()=>{
 const {games}=harness({
  getGame:async()=>view(),
  getContext:async()=>mainContext,
  privateError:Object.assign(Error('forbidden'),{status:403,code:'GAME_NOT_ACCESSIBLE'})
 });
 await games.enter(game,room);
 assert.equal(games.state.currentActionValue,null);
 assert.equal(games.state.context.decision_type,'HandleMainCard');
});

test('A pending draw value is discarded if the authoritative context belongs to a new turn',async()=>{
 let currentView=view();
 let currentContext=context();
 let failRefresh=false;
 const {games}=harness({
  getGame:async()=>{
   if(failRefresh){failRefresh=false;throw Object.assign(Error('offline'),{status:0});}
   return currentView;
  },
  getContext:async()=>currentContext,
  privateValue:11
 });
 await games.enter(game,room);
 failRefresh=true;
 const drawing=games.draw();
 // The accepted draw must be recorded before the intentionally failed refresh.
 await new Promise(resolve=>setImmediate(resolve));
 await drawing;
 assert.notEqual(games.state.currentActionValue,9);
 currentView=view({state_revision:6,active_turn:{id:turn2,turn_number:2,
  acting_account_id:me,started_at:far,deadline_at:farDeadline}});
 currentContext={...mainContext,turn_id:turn2,turn_number:2};
 await games.refresh();
 assert.equal(games.state.context.turn_id,turn2);
 assert.equal(games.state.currentActionValue,11);
});

test('Opening a Playing result preserves the GameView and can return to the table',async()=>{
 const {games,logs}=harness({result:resultPlaying});
 await games.enter(game,room);
 assert.equal(await games.openResult(),false);
 assert.equal(games.state.showResult,true);
 assert.equal(games.state.result.state,'Playing');
 assert.equal(games.state.view.id,game);
 assert.equal(games.state.terminal,false);
 assert.equal(games.closeResult(),true);
 assert.equal(games.state.showResult,false);
 assert.equal(games.state.view.id,game);
 assert.equal(logs.result,1);
 assert.equal(logs.commands.length,0,'closing a mid-round result is not a round confirmation');
});

test('Entering a live game loads the public scoreboard without opening the result view',async()=>{
 const {games,logs}=harness({
  getScoreboard:async()=>({players:[
   {account_id:me,username:'Alice',seat_index:0,game_total:10,score_reset_used:false},
   {account_id:bob,username:'Bob',seat_index:1,game_total:18,score_reset_used:false}]})
 });
 assert.equal(await games.enter(game,room),true);
 assert.deepEqual(games.state.scores,[
  {account_id:me,game_total:10},{account_id:bob,game_total:18}]);
 assert.equal(games.state.showResult,false);
 assert.equal(games.state.roundPopup,false);
 assert.equal(logs.scores,1);
 assert.equal(logs.result,0,'the scoreboard read is not a settlement read');
});

test('The scoreboard is read once per game and settlement reads refresh the totals',async()=>{
 const played={...resultPlaying,players:[
  {account_id:me,username:'Alice',seat_index:0,game_total:20,score_reset_used:false},
  {account_id:bob,username:'Bob',seat_index:1,game_total:26,score_reset_used:false}]};
 let current=view();
 const {games,logs}=harness({getGame:async()=>current,result:played,
  getScoreboard:async()=>({players:[
   {account_id:me,username:'Alice',seat_index:0,game_total:10,score_reset_used:false},
   {account_id:bob,username:'Bob',seat_index:1,game_total:18,score_reset_used:false}]})});
 await games.enter(game,room);
 current=view({state_revision:5});
 assert.equal(await games.refresh(),true);
 assert.equal(logs.scores,1,'a later refresh reuses the loaded scoreboard');
 assert.equal(await games.openResult(),false);
 assert.equal(games.state.scores[1].game_total,26,'the settlement payload refreshes the totals');
 assert.equal(logs.result,1);
 assert.equal(logs.scores,1,'a settlement read is not a second scoreboard read');
 assert.equal(games.closeResult(),true);
});

test('A failing scoreboard read leaves the placeholder without surfacing an error',async()=>{
 const {games,logs}=harness({
  getScoreboard:async()=>{throw Object.assign(Error('forbidden'),{status:403});}
 });
 assert.equal(await games.enter(game,room),true);
 assert.equal(games.state.scores,null);
 assert.equal(games.state.error,'');
 assert.equal(games.state.showResult,false);
 assert.equal(logs.scores,1);
});

test('A round transition opens the settlement popup once and closing enters the table',async()=>{
 let current=view();
 const {games,logs}=harness({getGame:async()=>current,result:resultPlaying});
 await games.enter(game,room);
 assert.equal(games.state.showResult,false);
 assert.equal(games.state.roundPopup,false);
 assert.equal(logs.result,0);
 // The backend settles and starts the next round in one step, so the client
 // only ever sees the phase move from active play back to InitialPeek.
 current=view({phase:'InitialPeek',active_turn:null,initial_peek_deadline_at:farDeadline,state_revision:5});
 assert.equal(await games.refresh(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.result,1);
 assert.equal(games.state.showResult,true);
 assert.equal(games.state.roundPopup,true);
 assert.equal(games.state.result.state,'Playing');
 assert.equal(games.closeResult(),true);
 assert.equal(games.state.showResult,false);
 assert.equal(games.state.roundPopup,false);
 assert.equal(games.state.view.phase,'InitialPeek');
 // Refreshing within the same InitialPeek must not reopen the popup.
 current=view({phase:'InitialPeek',active_turn:null,initial_peek_deadline_at:farDeadline,state_revision:6});
 await games.refresh();
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.result,1);
 assert.equal(games.state.showResult,false);
});

test('The next round reopens the initial peek window after the previous peek was ended',async()=>{
 const peekView=revision=>view({phase:'InitialPeek',active_turn:null,
  initial_peek_deadline_at:farDeadline,state_revision:revision,
  players:[
   {...player(me,'Alice',0,[{position:0,face_up:false},{position:1,face_up:false}]),
    initial_peek_completed:false,initial_peek_confirmed_positions:[]},
   {...player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:false}]),
    initial_peek_completed:false,initial_peek_confirmed_positions:[]}
  ]});
 let current=peekView(4);
 const {games,logs}=harness({getGame:async()=>current,result:resultPlaying});
 await games.enter(game,room);
 assert.equal(games.state.peekAllowed,true);
 // Ending round 1's peek window must not disable the window for later rounds.
 current=view({phase:'PlayerTurn',state_revision:5});
 assert.equal(await games.complete(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.peekAllowed,false);
 current=peekView(6);
 assert.equal(await games.refresh(),true);
 assert.equal(games.state.view.phase,'InitialPeek');
 assert.equal(games.state.peekAllowed,true,'the new round must accept peek clicks again');
 assert.equal(logs.commands.filter(command=>command[0]==='initialPeek').length,0);
});

test('Entering a game already in InitialPeek does not open a settlement popup',async()=>{
 const {games,logs}=harness({
  getGame:async()=>view({phase:'InitialPeek',active_turn:null,initial_peek_deadline_at:farDeadline}),
  result:resultPlaying
 });
 await games.enter(game,room);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.showResult,false);
 assert.equal(games.state.roundPopup,false);
 assert.equal(logs.result,0);
});

const intermission=(overrides={})=>view({phase:'RoundIntermission',active_turn:null,
 initial_peek_deadline_at:null,ready_deadline_at:farDeadline,
 draw_pile:{card_count:0},discard_pile:{card_count:0,top_card_value:null},
 players:[player(me,'Alice',0,[]),player(bob,'Bob',1,[])],...overrides});

test('RoundIntermission clears table secrets, opens the round popup once and waits',async()=>{
 let current=view();
 const {games,logs}=harness({getGame:async()=>current,result:resultPlaying});
 await games.enter(game,room);
 assert.equal(games.state.showResult,false);
 current=intermission({state_revision:5});
 assert.equal(await games.refresh(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.view.phase,'RoundIntermission');
 assert.equal(games.state.context,null);
 assert.equal(games.state.currentActionValue,null);
 assert.equal(games.state.readyRemainingSeconds>0,true);
 assert.equal(logs.result,1);
 assert.equal(games.state.showResult,true);
 assert.equal(games.state.roundPopup,true);
 assert.equal(games.closeResult(),true);
 assert.equal(games.state.showResult,false);
 assert.equal(games.state.view.phase,'RoundIntermission');
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.commands.length,1,'returning to the table confirms the next round');
 assert.equal(logs.commands[0][0],'readyForNextRound');
 assert.equal(games.state.command,null);
 // All-ready (or expiry) start: the next round begins without a second popup.
 current=view({phase:'InitialPeek',active_turn:null,initial_peek_deadline_at:farDeadline,state_revision:6});
 assert.equal(await games.refresh(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.result,1,'the settlement popup opens only when the round ends');
 assert.equal(games.state.showResult,false);
 assert.equal(games.state.view.phase,'InitialPeek');
 assert.equal(games.state.readyDeadlineMs,null);
});

test('readyUp confirms once and is ignored while ready or outside the intermission',async()=>{
 let current=view();
 const {games,logs}=harness({getGame:async()=>current,result:resultPlaying,
  commandResponses:{readyForNextRound:accepted}});
 await games.enter(game,room);
 assert.equal(await games.readyUp(),false,'no ready action during an ordinary turn');
 assert.equal(logs.commands.length,0);
 current=intermission({state_revision:5});
 await games.refresh();
 current=intermission({state_revision:5,
  players:[{...player(me,'Alice',0,[]),next_round_ready:true},player(bob,'Bob',1,[])]});
 assert.equal(await games.readyUp(),true);
 assert.equal(logs.commands.at(-1)[0],'readyForNextRound');
 assert.match(logs.commands.at(-1)[1],/^[0-9a-f-]{36}$/i);
 assert.equal(games.state.command,null);
 assert.equal(games.state.view.players.find(p=>p.account_id===me).next_round_ready,true);
 assert.equal(await games.readyUp(),false,'an already-ready player cannot confirm twice');
 assert.equal(logs.commands.length,1);
});

test('A rejected ready keeps waiting and reports the authoritative reason',async()=>{
 let current=intermission();
 const {games,logs}=harness({getGame:async()=>current,result:resultPlaying,
  commandResponses:{readyForNextRound:{status:'Rejected',replayed:false,
   reason:'INVALID_GAME_STATE',ready_result:null}}});
 await games.enter(game,room);
 assert.equal(await games.readyUp(),false);
 assert.equal(logs.commands.length,1);
 assert.equal(games.state.command,null);
 assert.equal(games.state.error,'游戏状态已变化，请同步权威视图。');
 assert.equal(games.state.view.phase,'RoundIntermission');
});

test('Closing the settlement after the ready deadline waits for the server transition',async()=>{
 const past='2000-01-01T00:00:00Z';
 let current=view();
 const {games,logs}=harness({getGame:async()=>current,result:resultPlaying});
 await games.enter(game,room);
 current=intermission({state_revision:5,ready_deadline_at:past});
 assert.equal(await games.refresh(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.readyRemainingSeconds,0);
 assert.equal(games.state.roundPopup,true);
 assert.equal(games.closeResult(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.commands.length,0,'an expired intermission leans on the server timeout');
 assert.equal(games.state.showResult,false);
});

test('Reopening the settlement while already ready does not confirm twice',async()=>{
 let current=view();
 const {games,logs}=harness({getGame:async()=>current,result:resultPlaying});
 await games.enter(game,room);
 current=intermission({state_revision:5,players:[
  {...player(me,'Alice',0,[]),next_round_ready:true},player(bob,'Bob',1,[])
 ]});
 await games.refresh();
 await new Promise(resolve=>setImmediate(resolve));
 // The round popup still opens, but this player is already ready.
 assert.equal(games.state.roundPopup,true);
 assert.equal(games.closeResult(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.commands.length,0,'an already-ready player is not confirmed again');
 // Reopening the settlement and returning sends nothing either.
 assert.equal(await games.openResult(),false);
 assert.equal(games.state.showResult,true);
 assert.equal(games.closeResult(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.commands.length,0,'the server already holds this player\'s ready');
});

test('Entering an unconfirmed intermission shows the settlement once and closing confirms',async()=>{
 const {games,logs}=harness({
  getGame:async()=>intermission({state_revision:5}),
  result:resultPlaying
 });
 await games.enter(game,room);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.roundPopup,true,'an unseen settlement is shown on entry');
 assert.equal(games.state.showResult,true);
 assert.equal(games.closeResult(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.commands.length,1);
 assert.equal(logs.commands[0][0],'readyForNextRound');
});

test('A failed confirmation keeps its error visible after the follow-up refresh',async()=>{
 const {games,logs}=harness({
  getGame:async()=>intermission({state_revision:5}),
  result:resultPlaying,
  commandResponses:{readyForNextRound:Object.assign(Error('确认失败：代理未转发'),{status:404})}
 });
 await games.enter(game,room);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.roundPopup,true);
 assert.equal(games.closeResult(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(logs.commands.length,1);
 assert.equal(logs.commands[0][0],'readyForNextRound');
 assert.equal(games.state.error,'确认失败：代理未转发','the failure survives the follow-up refresh');
 assert.equal(games.state.view.phase,'RoundIntermission');
 assert.equal(games.state.showResult,false);
});

test('Entering an intermission while already ready never shows a popup or command',async()=>{
 const {games,logs}=harness({
  getGame:async()=>intermission({state_revision:5,players:[
   {...player(me,'Alice',0,[]),next_round_ready:true},player(bob,'Bob',1,[])
  ]}),
  result:resultPlaying
 });
 await games.enter(game,room);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.showResult,false);
 assert.equal(games.state.roundPopup,false);
 assert.equal(logs.result,0);
 assert.equal(logs.commands.length,0);
});

test('A server-started round closes the stale settlement overlay',async()=>{
 let current=view();
 const {games,sockets}=harness({getGame:async()=>current,result:resultPlaying});
 await games.enter(game,room);
 current=intermission({state_revision:5});
 await games.refresh();
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.showResult,true);
 assert.equal(games.state.roundPopup,true);
 // The all-ready or timeout path starts the next round and broadcasts game.changed.
 current=view({phase:'InitialPeek',active_turn:null,
  initial_peek_deadline_at:farDeadline,state_revision:6});
 sockets[0].onChanged(game);
 for(let tick=0;tick<4;tick++)await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.view.phase,'InitialPeek');
 assert.equal(games.state.showResult,false,'a new round must not stay behind the old settlement');
 assert.equal(games.state.roundPopup,false);
});

test('An expired intermission polls into the next round and closes the settlement',async()=>{
 let current=view();
 const {games,logs,fire}=harness({getGame:async()=>current,result:resultPlaying,fakeTimers:true});
 await games.enter(game,room);
 current=intermission({state_revision:5,ready_deadline_at:'2000-01-01T00:00:00Z'});
 assert.equal(await games.refresh(),true);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(games.state.readyRemainingSeconds,0);
 assert.equal(games.state.showResult,true);
 // The first poll runs before the server transition lands.
 assert.equal(await fire(),true);
 assert.equal(games.state.view.phase,'RoundIntermission');
 // The timeout worker starts the next round; the next poll applies it.
 current=view({phase:'InitialPeek',active_turn:null,
  initial_peek_deadline_at:farDeadline,state_revision:6});
 assert.equal(await fire(),true);
 assert.equal(games.state.view.phase,'InitialPeek');
 assert.equal(games.state.showResult,false,'the stale settlement must not survive the timeout start');
 assert.equal(games.state.roundPopup,false);
 assert.equal(logs.game>=3,true,'the deadline poll refreshed authority without a socket event');
});
