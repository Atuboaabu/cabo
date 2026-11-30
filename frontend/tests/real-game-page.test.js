import test from 'node:test';
import assert from 'node:assert/strict';
import {realGameMarkup} from '../src/real-game-page.js';

const game='11111111-1111-4111-8111-111111111111';
const room='22222222-2222-4222-8222-222222222222';
const me='33333333-3333-4333-8333-333333333333';
const bob='44444444-4444-4444-8444-444444444444';
const turn='55555555-5555-4555-8555-555555555555';
const token='66666666-6666-4666-8666-666666666666';
const now='2026-11-30T10:00:00Z';
const deadline='2026-11-30T10:01:00Z';
function player(account_id,username,seat_index,hand){return {
 account_id,username,seat_index,hand_cards:hand,initial_peek_completed:true,
 initial_peek_confirmed_positions:[]
};}
function view(overrides={}){
 return {
  id:game,room_id:room,state:'Playing',phase:'PlayerTurn',viewer_account_id:me,
  players:[
   player(me,'Alice',0,[{position:0,face_up:false},{position:1,face_up:true,value:13}]),
   player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:false}])
  ],
  draw_pile:{card_count:10},discard_pile:{card_count:1,top_card_value:5},
  active_turn:{id:turn,turn_number:1,acting_account_id:me,started_at:now,deadline_at:deadline},
  active_ability:null,cabo_caller_account_id:null,final_turns_remaining_account_ids:[],
  initial_peek_deadline_at:null,server_time:now,schema_version:1,state_revision:4,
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
  deadline_at:deadline,server_time:now,state_revision:4,schema_version:1,
  ...overrides
 };
}
function state(overrides={}){
 return {
  view:view(),privateCards:new Map(),acceptedPositions:new Set(),remaining:2,
  loading:false,error:'',wsConnected:true,command:null,outcomeUnknown:false,
  remainingSeconds:null,peekAllowed:false,turnRemainingSeconds:45,context:context(),
  currentActionValue:null,abilityReveal:null,abilityRemainingSeconds:null,
  replaceSelection:[],abilitySelection:null,result:null,resultLoading:false,
  resultError:'',showResult:false,terminal:false,...overrides
 };
}
function roundPlayer(account_id,username,seat_index,overrides={}){
 return {
  account_id,username,seat_index,
  final_hand_cards:[{position:0,value:3},{position:1,value:7}],
  hand_sum:10,round_score:10,extra_penalty_points:0,
  is_cabo_caller:account_id===me,cabo_success:true,is_kamikaze:false,
  game_total_after:20,reset_applied:false,...overrides
 };
}
function result(overrides={}){
 return {
  game_session_id:game,state:'Completed',completed_at:now,active_round_number:null,
  latest_completed_round:{
   game_session_id:game,round_number:2,completed_at:now,cabo_caller_account_id:me,
   players:[roundPlayer(me,'Alice',0),roundPlayer(bob,'Bob',1,{
    is_cabo_caller:false,cabo_success:null,hand_sum:14,round_score:14,game_total_after:26
   })]
  },
  previous_rounds:[{
   round_number:1,completed_at:now,cabo_caller_account_id:null,
   players:[{account_id:me,seat_index:0,round_score:4},{account_id:bob,seat_index:1,round_score:6}]
  }],
  players:[
   {account_id:me,username:'Alice',seat_index:0,game_total:20,score_reset_used:false},
   {account_id:bob,username:'Bob',seat_index:1,game_total:26,score_reset_used:true}
  ],
  winner_account_ids:[me],server_time:now,...overrides
 };
}

test('The table never renders a hidden card value, even if one were attached',()=>{
 const defensive=view({
  players:[
   player(me,'Alice',0,[{position:0,face_up:false,value:12}]),
   player(bob,'Bob',1,[{position:0,face_up:false,value:12}])
  ]
 });
 const html=realGameMarkup(state({view:defensive}));
 assert.ok(html.includes('face-down'));
 assert.ok(!html.includes('>12<'));
 assert.ok(!/aria-label="[^"]*12/.test(html));
 assert.ok(!/title="[^"]*12/.test(html));
});

test('Settling hides even cards the server already marked face-up',()=>{
 const settling=view({phase:'Settling',active_turn:null});
 const html=realGameMarkup(state({view:settling,context:null,turnRemainingSeconds:null}));
 assert.ok(html.includes('轮次结算中'));
 assert.ok(!html.includes('face-up'));
 assert.ok(!html.includes('>13<'));
 assert.ok(!html.includes('realGameDraw'));
});

test('InitialPeek private values stay in visible text, never in ARIA or title',()=>{
 const initial=view({phase:'InitialPeek',active_turn:null,initial_peek_deadline_at:deadline,
  players:[
   {...player(me,'Alice',0,[{position:0,face_up:false},{position:1,face_up:false}]),
    initial_peek_completed:false,initial_peek_confirmed_positions:[]},
   player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:false}])
  ]});
 const html=realGameMarkup(state({
  view:initial,context:null,privateCards:new Map([[0,11]]),peekAllowed:true,
  remainingSeconds:30,turnRemainingSeconds:null
 }));
 assert.ok(html.includes('private-face'));
 assert.ok(html.includes('<strong class="secret-value">11</strong>')||html.includes('>11<'));
 assert.ok(!/aria-label="[^"]*牌面 11/.test(html));
 assert.ok(!/title="[^"]*Swap/.test(html));
});

test('A drawn card is shown only in the private panel for a DrawPile main card',()=>{
 const html=realGameMarkup(state({
  currentActionValue:6,
  context:context({
   decision_type:'HandleMainCard',main_card:{source:'DrawPile'},
   legal_actions:['DiscardDrawPileCard','SingleCardReplace'],
   replace_targets:[{owner_account_id:me,position:0,face_up:false}]
  })
 }));
 assert.ok(html.includes('仅你可见'));
 assert.ok(html.includes('<strong class="secret-value">6</strong>'));
 assert.ok(!/aria-label="[^"]*6/.test(html));
 assert.ok(!/title="[^"]*6/.test(html));
 assert.ok(!/data-[a-z-]*="[^"]*6/.test(html),'private value must not enter data attributes');
});

test('FinalTurns shows the caller/remaining players and does not offer CABO',()=>{
 const final=view({phase:'FinalTurns',cabo_caller_account_id:bob,
  final_turns_remaining_account_ids:[me]});
 const html=realGameMarkup(state({
  view:final,
  context:context({legal_actions:['DrawFromDrawPile','TakeFromDiscardPile']})
 }));
 assert.ok(html.includes('最后行动'));
 assert.ok(html.includes('CABO 呼叫者：Bob'));
 assert.ok(html.includes('剩余最后行动：Alice'));
 assert.ok(!html.includes('data-action="realGameCallCabo"'));
 assert.ok(html.includes('data-action="realGameDraw"'));
});

test('ObserveAbilityReveal renders a private value but no ability target value on the table',()=>{
 const observe=context({
  decision_type:'ObserveAbilityReveal',legal_actions:['EndAbility'],replace_targets:[],
  ability_reveal:{decision_token:token,ability_type:'Spy',
   target_owner_account_id:bob,target_position:0,ability_deadline_at:deadline}
 });
 const html=realGameMarkup(state({
  context:observe,abilityRemainingSeconds:12,
  abilityReveal:{value:6,deadlineMs:Date.parse(deadline)}
 }));
 assert.ok(html.includes('Spy 查看结果'));
 assert.ok(html.includes('<strong class="secret-value">6</strong>'));
 assert.ok(!/aria-label="[^"]*Spy 查看结果[^"]*6/.test(html));
});

test('Completed result uses GameResult only and labels the latest completed round accurately',()=>{
 const html=realGameMarkup(state({
  view:null,showResult:true,terminal:true,result:result()
 }));
 assert.ok(html.includes('对局结束'));
 assert.ok(html.includes('最近完成的轮次'));
 assert.ok(html.includes('第 2 轮结算'));
 assert.ok(html.includes('Alice'));
 assert.ok(html.includes('3: 3')||html.includes('1: 3'));
 assert.ok(html.includes('历史轮次'));
 assert.ok(!html.includes('当前轮结算'));
});

test('Terminal result offers returning to the room; in-progress result returns to the table',()=>{
 const completed=realGameMarkup(state({
  view:null,showResult:true,terminal:true,result:result()
 }));
 assert.ok(completed.includes('返回房间'));
 assert.ok(completed.includes('data-action="realGameBackToRoom"'));
 assert.ok(completed.includes('data-action="realGameBack"'));
 const playing=realGameMarkup(state({
  view:view(),showResult:true,terminal:false,
  result:result({state:'Playing',completed_at:null,active_round_number:2,
   winner_account_ids:[],latest_completed_round:null,previous_rounds:[]})
 }));
 assert.ok(playing.includes('data-action="realGameCloseResult"'));
 assert.ok(!playing.includes('realGameBackToRoom'));
});

test('Aborted result has no winner, and Playing result is explicitly incomplete',()=>{
 const aborted=realGameMarkup(state({
  showResult:true,terminal:true,
  result:result({state:'Aborted',winner_account_ids:[],completed_at:null,active_round_number:null})
 }));
 assert.ok(aborted.includes('对局已中止'));
 assert.ok(aborted.includes('无赢家'));
 const playing=realGameMarkup(state({
  view:view(),showResult:true,terminal:false,
  result:result({state:'Playing',completed_at:null,active_round_number:2,
   winner_account_ids:[],latest_completed_round:null,previous_rounds:[]})
 }));
 assert.ok(playing.includes('对局仍在进行'));
 assert.ok(playing.includes('尚未结束'));
 assert.ok(playing.includes('返回对局'));
});

test('GameView read failure shows the server error and keeps retry and exit actions',()=>{
 const html=realGameMarkup(state({
  view:null,error:'网络异常，暂时无法获取对局信息。',loading:false
 }));
 assert.ok(html.includes('state-panel-error'));
 assert.ok(html.includes('role="alert"'));
 assert.ok(html.includes('网络异常，暂时无法获取对局信息。'));
 assert.ok(html.includes('data-action="realGameRefresh"'));
 assert.ok(html.includes('data-action="realGameBack"'));
});

test('A pending GameView read is announced as busy and never renders a table',()=>{
 const html=realGameMarkup(state({view:null,error:'',loading:true}));
 assert.ok(html.includes('aria-busy="true"'));
 assert.ok(html.includes('正在从服务器读取权威 GameView'));
 assert.ok(!html.includes('class="game-felt"'));
});

test('Result read failure keeps retry, return-to-room and return-to-account exits',()=>{
 const html=realGameMarkup(state({
  view:null,showResult:true,terminal:true,result:null,
  resultError:'结果接口暂时不可用。',resultLoading:false
 }));
 assert.ok(html.includes('无法读取结算'));
 assert.ok(html.includes('role="alert"'));
 assert.ok(html.includes('结果接口暂时不可用。'));
 assert.ok(html.includes('data-action="realGameRefreshResult"'));
 assert.ok(html.includes('data-action="realGameBackToRoom"'));
 assert.ok(html.includes('data-action="realGameBack"'));
});
test('A pending result read is announced as busy and still offers an exit',()=>{
 const html=realGameMarkup(state({
  view:null,showResult:true,terminal:true,result:null,resultLoading:true
 }));
 assert.ok(html.includes('aria-busy="true"'));
 assert.ok(html.includes('正在读取结算'));
 assert.ok(html.includes('data-action="realGameBack"'));
});
