import test from 'node:test';
import assert from 'node:assert/strict';
import {createGameApi,GameApiError} from '../src/game-api.js';

const game='11111111-1111-4111-8111-111111111111';
const room='22222222-2222-4222-8222-222222222222';
const me='33333333-3333-4333-8333-333333333333';
const bob='44444444-4444-4444-8444-444444444444';
const turn='55555555-5555-4555-8555-555555555555';
const token='66666666-6666-4666-8666-666666666666';
const request='77777777-7777-4777-8777-777777777777';
const now='2026-11-30T10:00:00Z';
const later='2026-11-30T10:00:30Z';
const outcome={status:'Accepted',replayed:false,reason:null,draw_pile_result:null,discard_pile_result:null,ready_result:null};

const player=(account_id,username,seat_index,hand_cards)=>({
 account_id,username,seat_index,hand_cards,initial_peek_completed:true,
 initial_peek_confirmed_positions:[],next_round_ready:false
});
function gameView(overrides={}){
 return {
  id:game,room_id:room,state:'Playing',phase:'PlayerTurn',viewer_account_id:me,
  players:[
   player(me,'Alice',0,[{position:0,face_up:false},{position:1,face_up:true,value:7}]),
   player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:false}])
  ],
  draw_pile:{card_count:10},discard_pile:{card_count:2,top_card_value:5},
  active_turn:{id:turn,turn_number:1,acting_account_id:me,started_at:now,deadline_at:later},
  active_ability:null,cabo_caller_account_id:null,final_turns_remaining_account_ids:[],
  initial_peek_deadline_at:null,ready_deadline_at:null,server_time:now,schema_version:2,state_revision:3,
  ...overrides
 };
}
function decision(overrides={}){
 return {
  game_session_id:game,round_number:1,turn_id:turn,turn_number:1,account_id:me,
  decision_type:'ChooseAction',main_card:null,
  legal_actions:['DrawFromDrawPile','TakeFromDiscardPile','CallCabo'],
  replace_targets:[{owner_account_id:me,position:0,face_up:false}],
  replace_placement:null,ability_targets:null,ability_reveal:null,
  deadline_at:later,server_time:now,state_revision:3,schema_version:1,
  ...overrides
 };
}
function roundPlayer(account_id,username,seat_index,overrides={}){
 return {
  account_id,username,seat_index,
  final_hand_cards:[{position:0,value:3},{position:1,value:7}],
  hand_sum:10,round_score:10,extra_penalty_points:0,
  is_cabo_caller:account_id===me,cabo_success:true,is_kamikaze:false,
  game_total_after:24,reset_applied:false,...overrides
 };
}
function completedResult(overrides={}){
 return {
  game_session_id:game,state:'Completed',completed_at:now,active_round_number:null,
  latest_completed_round:{
   game_session_id:game,round_number:2,completed_at:now,cabo_caller_account_id:me,
   players:[roundPlayer(me,'Alice',0),roundPlayer(bob,'Bob',1,{
    is_cabo_caller:false,cabo_success:null,hand_sum:14,round_score:14,game_total_after:30
   })]
  },
  previous_rounds:[{
   round_number:1,completed_at:now,cabo_caller_account_id:null,
   players:[{account_id:me,seat_index:0,round_score:4},{account_id:bob,seat_index:1,round_score:6}]
  }],
  players:[
   {account_id:me,username:'Alice',seat_index:0,game_total:24,score_reset_used:false},
   {account_id:bob,username:'Bob',seat_index:1,game_total:30,score_reset_used:true}
  ],
  winner_account_ids:[me],server_time:now,...overrides
 };
}
function fakeFetch(body,status=200){
 const calls=[];
 const fetchImpl=async(url,options={})=>{
  calls.push({url,options});
  return {status,async json(){return structuredClone(body);}};
 };
 return {fetchImpl,calls};
}
function apiFor(body,status=200){
 const fake=fakeFetch(body,status);
 const api=createGameApi({baseUrl:'https://games.example',fetchImpl:fake.fetchImpl});
 return {api,calls:fake.calls};
}
function throwFetch(error){
 const calls=[];
 const fetchImpl=async(url,options={})=>{calls.push({url,options});throw error;};
 return {api:createGameApi({baseUrl:'https://games.example',fetchImpl}),calls};
}

test('GameView validator accepts hidden faces, FinalTurns and Settling',async()=>{
 const {api}=apiFor(gameView());
 assert.equal((await api.getGame(game)).id,game);
 const final={...gameView(),phase:'FinalTurns',cabo_caller_account_id:bob,
  final_turns_remaining_account_ids:[me]};
 const {api:finalApi}=apiFor(final);
 assert.equal((await finalApi.getGame(game)).phase,'FinalTurns');
 const settling={...gameView(),phase:'Settling',active_turn:null};
 const {api:settlingApi}=apiFor(settling);
 assert.equal((await settlingApi.getGame(game)).phase,'Settling');
});

test('GameView rejects hidden cards that leak value or violate phase shape',async()=>{
 const leaked=gameView();
 leaked.players[0].hand_cards[0].value=9;
 const {api}=apiFor(leaked);
 await assert.rejects(api.getGame(game),e=>e instanceof GameApiError&&e.code==='INVALID_RESPONSE');
 const badTurn=gameView({phase:'Settling'});
 const {api:badTurnApi}=apiFor(badTurn);
 await assert.rejects(badTurnApi.getGame(game),e=>e.code==='INVALID_RESPONSE');
 const badAbility=gameView({active_ability:{ability_type:'Swap',target_owner_account_id:bob,target_position:0}});
 const {api:badAbilityApi}=apiFor(badAbility);
 await assert.rejects(badAbilityApi.getGame(game),e=>e.code==='INVALID_RESPONSE');
});

test('GameView accepts the RoundIntermission phase with ready fields',async()=>{
 const intermission=gameView({
  phase:'RoundIntermission',active_turn:null,
  players:[
   player(me,'Alice',0,[]),
   {...player(bob,'Bob',1,[]),next_round_ready:true}
  ],
  draw_pile:{card_count:0},discard_pile:{card_count:0,top_card_value:null},
  ready_deadline_at:later
 });
 const {api}=apiFor(intermission);
 assert.equal((await api.getGame(game)).phase,'RoundIntermission');
 const v1=gameView({schema_version:1});
 delete v1.ready_deadline_at;
 v1.players.forEach(p=>{delete p.next_round_ready;});
 const {api:v1Api}=apiFor(v1);
 assert.equal((await v1Api.getGame(game)).schema_version,1);
});

test('GameView v3 embeds a decision context only for the acting viewer',async()=>{
 const embedded=gameView({schema_version:3,decision_context:decision()});
 const {api}=apiFor(embedded);
 const accepted=await api.getGame(game);
 assert.equal(accepted.decision_context.turn_id,turn);

 const idle=gameView({schema_version:3,decision_context:null});
 assert.equal((await apiFor(idle).api.getGame(game)).decision_context,null);

 const waiting=gameView({schema_version:3,decision_context:null,
  active_turn:{id:turn,turn_number:1,acting_account_id:bob,started_at:now,deadline_at:later}});
 assert.equal((await apiFor(waiting).api.getGame(game)).decision_context,null,
  'a non-acting viewer gets no context');

 const missing=gameView({schema_version:3});
 await assert.rejects(apiFor(missing).api.getGame(game),e=>e.code==='INVALID_RESPONSE',
  'v3 must state decision_context explicitly');

 const mismatched=gameView({schema_version:3,
  active_turn:{id:turn,turn_number:1,acting_account_id:bob,started_at:now,deadline_at:later},
  decision_context:decision()});
 await assert.rejects(apiFor(mismatched).api.getGame(game),e=>e.code==='INVALID_RESPONSE',
  'the viewer must be the acting player');

 const malformed=gameView({schema_version:3,decision_context:decision({decision_type:'Unknown'})});
 await assert.rejects(apiFor(malformed).api.getGame(game),e=>e.code==='INVALID_RESPONSE');
});

test('Command outcomes may carry a state revision',async()=>{
 const withRevision={status:'Accepted',replayed:false,reason:null,
  state_revision:9,draw_pile_result:null};
 assert.equal((await apiFor(withRevision).api.drawFromDrawPile(game,request)).state_revision,9);

 const negative={...withRevision,state_revision:-1};
 await assert.rejects(apiFor(negative).api.drawFromDrawPile(game,request),
  e=>e.code==='INVALID_RESPONSE');

 const wrongType={...withRevision,state_revision:'9'};
 await assert.rejects(apiFor(wrongType).api.drawFromDrawPile(game,request),
  e=>e.code==='INVALID_RESPONSE');

 const legacy={status:'Accepted',replayed:false,reason:null,draw_pile_result:null};
 assert.equal((await apiFor(legacy).api.drawFromDrawPile(game,request)).state_revision,undefined);
});

test('RoundIntermission views must carry a ready deadline and a settled shape',async()=>{
 const intermission=overrides=>gameView({phase:'RoundIntermission',active_turn:null,
  players:[
   player(me,'Alice',0,[]),
   player(bob,'Bob',1,[])
  ],
  draw_pile:{card_count:0},discard_pile:{card_count:0,top_card_value:null},
  ready_deadline_at:later,...overrides});
 const noDeadline=apiFor(intermission({ready_deadline_at:null}));
 await assert.rejects(noDeadline.api.getGame(game),e=>e.code==='INVALID_RESPONSE');
 const withTurn=apiFor(intermission({active_turn:{id:turn,turn_number:1,
  acting_account_id:me,started_at:now,deadline_at:later}}));
 await assert.rejects(withTurn.api.getGame(game),e=>e.code==='INVALID_RESPONSE');
 const missingFlag=intermission();
 delete missingFlag.players[0].next_round_ready;
 const missingFlagApi=apiFor(missingFlag);
 await assert.rejects(missingFlagApi.api.getGame(game),e=>e.code==='INVALID_RESPONSE');
 const v1Intermission=apiFor(intermission({schema_version:1}));
 await assert.rejects(v1Intermission.api.getGame(game),e=>e.code==='INVALID_RESPONSE');
});

test('Ready outcomes are typed and the command posts only request_id',async()=>{
 const {api,calls}=apiFor({status:'Accepted',replayed:false,reason:null,
  ready_result:{all_players_ready:false}});
 const out=await api.readyForNextRound(game,request);
 assert.equal(out.ready_result.all_players_ready,false);
 assert.equal(calls.length,1);
 assert.equal(calls[0].url,'https://games.example/games/'+game+'/commands/ready-for-next-round');
 assert.equal(calls[0].options.method,'POST');
 assert.deepEqual(JSON.parse(calls[0].options.body),{request_id:request});
 const {api:rejected}=apiFor({status:'Rejected',replayed:false,reason:'INVALID_GAME_STATE',ready_result:null});
 assert.equal((await rejected.readyForNextRound(game,request)).status,'Rejected');
 const {api:bad}=apiFor({status:'Accepted',replayed:false,reason:null,
  ready_result:{all_players_ready:'yes'}});
 await assert.rejects(bad.readyForNextRound(game,request),e=>e.code==='INVALID_RESPONSE');
});

test('DecisionContext validates each decision shape and the ChooseAction alternatives',async()=>{
 const {api}=apiFor(decision());
 assert.equal((await api.getDecisionContext(game)).decision_type,'ChooseAction');
 const malformed=decision({main_card:{source:'DrawPile'}});
 const {api:bad}=apiFor(malformed);
 await assert.rejects(bad.getDecisionContext(game),e=>e.code==='INVALID_RESPONSE');
 const noAction=decision({legal_actions:['SingleCardReplace']});
 const {api:noActionApi}=apiFor(noAction);
 await assert.rejects(noActionApi.getDecisionContext(game),e=>e.code==='INVALID_RESPONSE');
 const observe=decision({
  decision_type:'ObserveAbilityReveal',legal_actions:['EndAbility'],
  replace_targets:[],ability_reveal:{
   decision_token:token,ability_type:'Peek',target_owner_account_id:me,
   target_position:0,ability_deadline_at:later
  }
 });
 const {api:observeApi}=apiFor(observe);
 assert.equal((await observeApi.getDecisionContext(game)).decision_type,'ObserveAbilityReveal');
 const target=decision({
  decision_type:'ChooseAbilityTarget',legal_actions:['ConfirmPeekTarget','EndAbility'],
  replace_targets:[],ability_targets:{
   decision_token:token,ability_type:'Peek',ability_deadline_at:later,
   peek_candidates:[{owner_account_id:me,position:0,face_up:false}],
   spy_candidates:[],swap_own_candidates:[],swap_other_candidates:[]
  }
 });
 const {api:targetApi}=apiFor(target);
 assert.equal((await targetApi.getDecisionContext(game)).ability_targets.ability_type,'Peek');
});

test('Private endpoints reject values outside the authorized card range',async()=>{
 const {api}=apiFor({value:14});
 await assert.rejects(api.getCurrentActionPrivateView(game),e=>e.code==='INVALID_RESPONSE');
 const {api:badReveal}=apiFor({
  game_session_id:game,round_number:1,turn_id:turn,turn_number:1,account_id:me,
  ability_type:'Peek',target_owner_account_id:bob,target_position:0,value:15,
  reveal_deadline_at:later,server_time:now,state_revision:3
 });
 await assert.rejects(badReveal.getAbilityReveal(game),e=>e.code==='INVALID_RESPONSE');
 const {api:peek}=apiFor({
  game_session_id:game,account_id:me,revealed_cards:[{position:0,value:8}],
  remaining_peek_count:1,deadline_at:later,server_time:now
 });
 assert.equal((await peek.getInitialPeekView(game)).revealed_cards[0].value,8);
});

test('Every command uses the exact route, method and request payload',async()=>{
 const cases=[
  ['drawFromDrawPile',[],'draw-from-drawpile',{}],
  ['takeFromDiscardPile',[],'take-from-discardpile',{}],
  ['discardDrawPileCard',[],'discard-drawpile-card',{}],
  ['singleCardReplace',[2],'single-card-replace',{position:2}],
  ['multiCardReplace',[[0,2]],'multi-card-replace',{positions:[0,2]}],
  ['discardDrawPileCardWithAbility',['Spy'],'discard-drawpile-card-with-ability',{ability:'Spy'}],
  ['completeReplacePlacement',[token,{kind:'MainCardSide',side:'Left'}],
   'complete-replace-placement',{decision_token:token,choice:{kind:'MainCardSide',side:'Left'}}],
  ['confirmAbilityTarget',[token,{kind:'SwapTargets',own_position:0,
   other_owner_account_id:bob,other_position:1}],'confirm-ability-target',
   {decision_token:token,target:{kind:'SwapTargets',own_position:0,
    other_owner_account_id:bob,other_position:1}}],
  ['endAbility',[token],'end-ability',{decision_token:token}],
  ['undoAbilityDiscard',[token],'undo-ability-discard',{decision_token:token}],
  ['callCabo',[],'call-cabo',{}],
  ['readyForNextRound',[],'ready-for-next-round',{}]
 ];
 for(const [method,args,suffix,payload] of cases){
  const {api,calls}=apiFor(outcome);
  const result=await api[method](game,request,...args);
  assert.equal(result.status,'Accepted');
  assert.equal(calls.length,1);
  assert.equal(calls[0].url,'https://games.example/games/'+game+'/commands/'+suffix);
  assert.equal(calls[0].options.method,'POST');
  assert.equal(calls[0].options.credentials,'include');
  assert.deepEqual(JSON.parse(calls[0].options.body),{request_id:request,...payload});
 }
});

test('InitialPeek commands and typed outcomes are validated',async()=>{
 const {api,calls}=apiFor({status:'Accepted',replayed:false,reason:null,
  peek_result:{position:1,value:6,remaining_peek_count:1,deadline_at:later}});
 const peek=await api.initialPeek(game,request,1);
 assert.equal(peek.peek_result.value,6);
 assert.equal(calls[0].url,'https://games.example/games/'+game+'/commands/initial-peek');
 assert.deepEqual(JSON.parse(calls[0].options.body),{request_id:request,position:1});
 const {api:completeApi,calls:completeCalls}=apiFor({status:'Accepted',replayed:false,
  reason:null,complete_result:{all_players_completed:false}});
 await completeApi.completeInitialPeek(game,request);
 assert.deepEqual(JSON.parse(completeCalls[0].options.body),{request_id:request});
 const {api:drawApi}=apiFor({status:'Accepted',replayed:false,reason:null,
  draw_pile_result:{value:13}});
 assert.equal((await drawApi.drawFromDrawPile(game,request)).draw_pile_result.value,13);
 const {api:badDraw}=apiFor({status:'Accepted',replayed:false,reason:null,
  draw_pile_result:{value:14}});
 await assert.rejects(badDraw.drawFromDrawPile(game,request),e=>e.code==='INVALID_RESPONSE');
});

test('Malformed local command arguments never send a request',async()=>{
 const {api,calls}=apiFor(outcome);
 assert.throws(()=>api.singleCardReplace(game,request,-1),GameApiError);
 assert.throws(()=>api.multiCardReplace(game,request,[1,1]),GameApiError);
 assert.throws(()=>api.discardDrawPileCardWithAbility(game,request,'Draw'),GameApiError);
 assert.throws(()=>api.confirmAbilityTarget(game,request,token,
  {kind:'SpyTarget',owner_account_id:'not-a-uuid',position:0}),GameApiError);
 assert.throws(()=>api.confirmAbilityTarget(game,request,token,
  {kind:'PeekTarget',position:0,extra:true}),GameApiError);
 assert.throws(()=>api.initialPeek(game,'not-a-uuid',0),GameApiError);
 assert.throws(()=>api.readyForNextRound(game,'not-a-uuid'),GameApiError);
 assert.equal(calls.length,0);
});

test('Write transport failures are outcome-unknown; reads remain retryable',async()=>{
 const {api}=throwFetch(new TypeError('offline'));
 await assert.rejects(api.getGame(game),e=>e.code==='NETWORK_ERROR'&&e.outcomeUnknown===false);
 await assert.rejects(api.drawFromDrawPile(game,request),
  e=>e.code==='NETWORK_ERROR'&&e.outcomeUnknown===true);
});

test('HTTP errors expose status/code without fabricating an outcome',async()=>{
 const fake=fakeFetch({code:'GAME_STATE_INVALID'},409);
 const api=createGameApi({baseUrl:'https://games.example',fetchImpl:fake.fetchImpl});
 await assert.rejects(api.getGame(game),e=>e.status===409&&e.code==='GAME_STATE_INVALID'&&
  e.outcomeUnknown===false);
 const writeFake=fakeFetch({code:'INTERNAL'},500);
 const writeApi=createGameApi({baseUrl:'https://games.example',fetchImpl:writeFake.fetchImpl});
 await assert.rejects(writeApi.drawFromDrawPile(game,request),
  e=>e.status===500&&e.outcomeUnknown===true);
});

test('GameResult accepts completed/playing shapes and rejects winners when aborted',async()=>{
 const {api}=apiFor(completedResult());
 const result=await api.getResult(game);
 assert.equal(result.state,'Completed');
 assert.equal(result.latest_completed_round.players[0].final_hand_cards[0].value,3);
 const playing=completedResult({
  state:'Playing',completed_at:null,active_round_number:2,
  latest_completed_round:null,previous_rounds:[],winner_account_ids:[]
 });
 const {api:playingApi}=apiFor(playing);
 assert.equal((await playingApi.getResult(game)).state,'Playing');
 const aborted=completedResult({state:'Aborted',winner_account_ids:[me]});
 const {api:abortedApi}=apiFor(aborted);
 await assert.rejects(abortedApi.getResult(game),e=>e.code==='INVALID_RESPONSE');
});

test('The scoreboard reads the validated public progress from the result endpoint',async()=>{
 const playing=completedResult({state:'Playing',completed_at:null,active_round_number:2,
  latest_completed_round:null,previous_rounds:[],winner_account_ids:[]});
 const {api,calls}=apiFor(playing);
 const board=await api.getScoreboard(game);
 assert.ok(calls[0].url.endsWith('/games/'+game+'/result'));
 assert.deepEqual(board.players.map(p=>[p.account_id,p.game_total]),[[me,24],[bob,30]]);
 const invalid=apiFor(completedResult({players:[]}));
 await assert.rejects(invalid.api.getScoreboard(game),e=>e.code==='INVALID_RESPONSE');
});
