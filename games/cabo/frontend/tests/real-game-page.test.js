import test from 'node:test';
import assert from 'node:assert/strict';
import {realGameMarkup, abilityPickComplete} from '../src/real-game-page.js';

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
 initial_peek_confirmed_positions:[],next_round_ready:false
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
  resultError:'',showResult:false,roundPopup:false,terminal:false,...overrides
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

test('A growing own hand exposes its count so cards can size to the seat width',()=>{
 const hand=Array.from({length:7},(_,i)=>({position:i,face_up:false}));
 const html=realGameMarkup(state({view:view({players:[
  player(me,'Alice',0,hand),
  player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:false}])
 ]})}));
 assert.ok(html.includes('class="self-hand" style="--hand-count:7"'),
  'the hand exposes its count for width-aware card sizing');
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

test('A plain drawn card shows only its number in the popup',()=>{
 const html=realGameMarkup(state({
  currentActionValue:6,
  context:context({
   decision_type:'HandleMainCard',main_card:{source:'DrawPile'},
   legal_actions:['DiscardDrawPileCard','SingleCardReplace'],
   replace_targets:[{owner_account_id:me,position:0,face_up:false}]
  })
 }));
 assert.ok(html.includes('data-real-game-drawn'));
 assert.ok(html.includes('role="dialog"'));
 assert.ok(html.includes('<span class="drawn-card-number">6</span>'),'the face is just the number');
 assert.ok(!html.includes('drawn-card-ability'),'no ability block on a plain card');
 assert.ok(!html.includes('仅你可见'),'privacy hints are removed');
 assert.ok(!html.includes('drawn-card-note'),'rule explanations are removed');
 assert.ok(!html.includes('普通牌'),'no "plain card" caption');
 assert.ok(html.includes('查看这张牌'));
 assert.ok(html.includes('弃掉抽到的牌 · 不发动功能'),'plain discard forfeits the ability');
 assert.ok(!html.includes('secret-card'),'the inline private block is gone');
 assert.ok(!html.includes('realGameUseAbility'),'value 6 has no ability action');
 assert.ok(!/aria-label="[^"]*6/.test(html));
 assert.ok(!/title="[^"]*6/.test(html));
 assert.ok(!/data-[a-z-]*="[^"]*6/.test(html),'private value must not enter data attributes');
});

test('An ability drawn card shows number plus ability name and the matching action',()=>{
 const html=realGameMarkup(state({
  currentActionValue:7,
  context:context({
   decision_type:'HandleMainCard',main_card:{source:'DrawPile'},
   legal_actions:['DiscardDrawPileCard','UsePeek','SingleCardReplace'],
   replace_targets:[{owner_account_id:me,position:0,face_up:false}]
  })
 }));
 assert.ok(html.includes('<span class="drawn-card-number">7</span>'));
 assert.ok(html.includes('<span class="drawn-card-ability">Peek</span>'),'the face reads "7 Peek"');
 assert.ok(html.includes('data-action="realGameUseAbility:Peek"'));
 assert.ok(html.includes('弃掉并发动 Peek'),'the ability is operated together with the card');
 assert.ok(!html.includes('秘密查看自己 1 张背面牌'),'no rule text on the card');
 assert.ok(!html.includes('功能牌'),'no redundant "function card" wording');
 const popup=html.slice(html.indexOf('data-real-game-drawn'));
 assert.ok(!popup.includes('card-corner'),'no corner numbers');
});

test('A dismissed popup leaves no drawn value on the page',()=>{
 const state_=state({
  currentActionValue:7,
  context:context({
   decision_type:'HandleMainCard',main_card:{source:'DrawPile'},
   legal_actions:['DiscardDrawPileCard','UsePeek','SingleCardReplace'],
   replace_targets:[{owner_account_id:me,position:0,face_up:false}]
  })
 });
 const html=realGameMarkup(state_,{showDrawnCard:false});
 assert.ok(!html.includes('data-real-game-drawn'));
 assert.ok(!html.includes('>7<'));
 assert.ok(!html.includes('drawn-card-number'));
 assert.ok(!html.includes('弃掉并发动'));
 assert.ok(html.includes('查看这张牌'));
});

test('A taken discard card uses the same popup without private or ability actions',()=>{
 const html=realGameMarkup(state({
  context:context({
   decision_type:'HandleMainCard',main_card:{source:'DiscardPile',value:11},
   legal_actions:['SingleCardReplace'],
   replace_targets:[{owner_account_id:me,position:0,face_up:false}]
  })
 }));
 assert.ok(html.includes('data-real-game-drawn'));
 assert.ok(html.includes('弃牌堆顶牌'));
 assert.ok(html.includes('<span class="drawn-card-number">11</span>'));
 assert.ok(html.includes('<span class="drawn-card-ability">Swap</span>'));
 assert.ok(!html.includes('realGameUseAbility'),'take-from-discard never triggers an ability');
 assert.ok(!html.includes('仅你可见'));
 assert.ok(!html.includes('从弃牌堆取牌不发动功能'));
 assert.ok(!html.includes('main-card-public'));
});

test('ChooseAction renders no action panel or bottom bar, and utilities live in the header menu',()=>{
 const html=realGameMarkup(state());
 assert.ok(html.includes('data-action="realGameDraw"'),'the draw pile itself is the draw action');
 assert.ok(html.includes('data-action="realGameTakeDiscard"'),'the discard pile itself is the take action');
 assert.ok(!html.includes('action-panel'),'the action panel is removed');
 assert.ok(!html.includes('action-buttons'),'no detached action button row');
 assert.ok(!html.includes('command-rail'),'nothing renders below the table without a decision');
 assert.ok(!html.includes('real-table-bottom'),'the bottom utility bar is removed from the play screen');
 const header=html.slice(html.indexOf('class="game-header"'),html.indexOf('class="table-zone"'));
 assert.ok(header.includes('data-action="realGameCallCabo"'),'CABO is offered beside the turn clock');
 assert.ok(header.indexOf('data-real-game-timer')<header.indexOf('data-action="realGameCallCabo"'),
  'CABO follows the timer in the header');
 assert.ok(header.includes('class="game-menu"'));
 assert.ok(header.includes('data-action="realGameRefresh"'));
 assert.ok(header.includes('data-action="realGameResult"'));
 assert.ok(header.includes('data-action="realGameBack"'));
 assert.ok(!header.includes('已连接'),'connection status stays hidden while connected');
 assert.ok(!html.includes('点击牌桌中央的抽牌堆或弃牌堆取牌。'));
 assert.ok(!html.includes('右上角的「呼叫 CABO」'));
 assert.ok(!html.includes('ability-legend'),'the ability legend bar is removed');
 assert.ok(!html.includes('仅从抽牌堆抽到并弃掉时发动'));
});

test('The CABO slot holds its place across turns and only changes availability',()=>{
 const tag=html=>(html.match(/<button[^>]*data-action="realGameCallCabo"[^>]*>/)||[''])[0];
 const mine=tag(realGameMarkup(state()));
 assert.match(mine,/class="gold small cabo-action"/,'my turn lights the slot');
 assert.doesNotMatch(mine,/disabled/,'my turn leaves it clickable');
 const theirs=tag(realGameMarkup(state({
  view:view({active_turn:{id:turn,turn_number:2,acting_account_id:bob,started_at:now,deadline_at:deadline}}),
  context:null
 })));
 assert.match(theirs,/class="quiet small cabo-action"/,'the slot stays while Bob acts');
 assert.match(theirs,/disabled/,'it is unavailable outside my turn');
 const afterDraw=tag(realGameMarkup(state({
  context:context({decision_type:'HandleMainCard',legal_actions:['DiscardDrawPileCard','SingleCardReplace'],
   main_card:{source:'DrawPile',value:7}}),currentActionValue:7
 })));
 assert.match(afterDraw,/class="quiet small cabo-action"/,'the slot survives my own draw step');
 assert.match(afterDraw,/disabled/,'CABO cannot be called after drawing');
});

test('The host gets a disband action in the more menu',()=>{
 const html=realGameMarkup(state(),{isHost:true});
 assert.ok(html.includes('data-action="realGameDisband">解散房间'),'the host menu offers disband');
 assert.ok(html.indexOf('data-action="realGameResult"')<html.indexOf('data-action="realGameDisband"'),
  'disband sits after the result action');
 assert.ok(html.indexOf('data-action="realGameDisband"')<html.indexOf('data-action="realGameBack"'),
  'disband sits before the plain back action');
 assert.ok(html.includes('class="menu-item danger"'),'disband uses the danger treatment');
});

test('Non-hosts cannot see the disband action',()=>{
 const html=realGameMarkup(state());
 assert.ok(!html.includes('realGameDisband'),'the action is absent without the host flag');
 assert.ok(!html.includes('解散房间'));
});

test('A dropped realtime connection surfaces in the header and inside the menu',()=>{
 const html=realGameMarkup(state({wsConnected:false}));
 assert.ok(html.includes('class="conn-warning"'),'the header warns only when the socket is down');
 assert.ok(html.includes('● 未连接'));
 assert.ok(html.includes('实时连接已断开'));
});

test('HandleMainCard lives in the seat strip, never in a rail or a detached panel',()=>{
 const html=realGameMarkup(state({
  currentActionValue:6,
  context:context({
   decision_type:'HandleMainCard',main_card:{source:'DrawPile'},
   legal_actions:['DiscardDrawPileCard','SingleCardReplace'],
   replace_targets:[{owner_account_id:me,position:0,face_up:false}]
  })
 }));
 const strip=html.slice(html.indexOf('class="seat-strip"'),html.indexOf('class="self-name"'));
 assert.ok(strip.includes('查看这张牌'),'the popup can be reopened from the strip');
 assert.ok(strip.includes('弃掉抽到的牌 · 不发动功能'));
 assert.ok(!strip.includes('realGameReplaceSelected'),'replace waits for a selected card');
 assert.ok(strip.includes('点击自己的手牌选择要替换的牌'));
 assert.ok(html.includes('class="table-status"')===false,'a plain own turn needs no status line');
 assert.ok(!html.includes('command-rail'));
 assert.ok(!html.includes('felt-notice'));
 assert.ok(!html.includes('real-table-bottom'));
 assert.ok(!html.includes('action-panel'));
});

test('Seat score chips show cumulative totals for every seat',()=>{
 const html=realGameMarkup(state({scores:[
  {account_id:me,game_total:12},{account_id:bob,game_total:7}
 ]}));
 const chips=html.match(/class="seat-score"/g)||[];
 assert.equal(chips.length,2,'one chip per seat');
 const self=html.slice(html.indexOf('class="self-name"'),html.indexOf('class="self-hand"'));
 assert.ok(self.includes('累计 <b>12</b>'));
 assert.ok(self.includes('本局累计 12 分'));
 assert.ok(html.includes('累计 <b>7</b>'));
});

test('Seat score chips keep a stable placeholder until totals load',()=>{
 const html=realGameMarkup(state());
 const chips=html.match(/class="seat-score"/g)||[];
 assert.equal(chips.length,2,'the chip slot is reserved before totals arrive');
 assert.ok(html.includes('累计 <b>—</b>'));
 assert.ok(html.includes('正在读取本局累计分数'));
});

test('Selecting a hand card adds the replace action to the same strip',()=>{
 const html=realGameMarkup(state({
  currentActionValue:6,replaceSelection:[0],
  context:context({
   decision_type:'HandleMainCard',main_card:{source:'DrawPile'},
   legal_actions:['DiscardDrawPileCard','SingleCardReplace'],
   replace_targets:[{owner_account_id:me,position:0,face_up:false}]
  })
 }));
 const strip=html.slice(html.indexOf('class="seat-strip"'),html.indexOf('class="self-name"'));
 assert.ok(strip.includes('替换选中的 1 张'));
 assert.ok(strip.includes('data-action="realGameClearSelection"'));
 assert.ok(strip.includes('已选 1 张'));
});

test('ChooseAbilityTarget keeps only a hint and escape hatch in the strip',()=>{
 const html=realGameMarkup(state({
  context:context({
   decision_type:'ChooseAbilityTarget',legal_actions:['Spy','EndAbility'],
   ability_targets:{decision_token:token,ability_type:'Spy',
    peek_candidates:[],spy_candidates:[{owner_account_id:bob,position:0,face_up:false}],
    swap_own_candidates:[],swap_other_candidates:[]}
  }),
  abilityRemainingSeconds:20
 }));
 const strip=html.slice(html.indexOf('class="seat-strip"'),html.indexOf('class="self-name"'));
 assert.ok(strip.includes('在牌桌上点击要查看的牌'));
 assert.ok(strip.includes('data-real-game-ability-timer'),'the countdown follows the strip');
 assert.ok(strip.includes('结束能力'));
 assert.ok(!strip.includes('确认查看对方这张'),'confirmation belongs to the dialog, not the strip');
 assert.ok(!html.includes('target-group'),'no duplicated candidate list');
 assert.ok(!html.includes('choice-button'));
 assert.ok(!html.includes('command-rail'));
 assert.ok(!html.includes('felt-notice'));
});

test('A complete Spy pick opens a confirmation dialog naming only public seats and positions',()=>{
 const spy={decision_token:token,ability_type:'Spy',peek_candidates:[],
  spy_candidates:[{owner_account_id:bob,position:0,face_up:false}],
  swap_own_candidates:[],swap_other_candidates:[]};
 const sel={type:'Spy',ownerAccountId:bob,position:0};
 const html=realGameMarkup(state({
  context:context({decision_type:'ChooseAbilityTarget',legal_actions:['Spy','EndAbility'],ability_targets:spy}),
  abilitySelection:sel
 }));
 assert.ok(html.includes('data-real-game-pick'));
 assert.ok(html.includes('class="modal pick-modal"'));
 assert.ok(html.includes('Spy 确认目标'));
 assert.ok(html.includes('Bob · 第 1 张牌'));
 assert.ok(html.includes('data-action="realGameConfirmAbility"'));
 assert.ok(html.includes('data-action="realGameResetPick"'));
 const dialog=html.slice(html.indexOf('data-real-game-pick'));
 assert.ok(!dialog.includes('13'),'no card value may appear in the confirmation');
 assert.ok(!/aria-[a-z]+="[^"]*牌面/.test(dialog));
 assert.ok(!html.includes('data-real-game-reveal'),'the reveal only follows confirmation');
});

test('An incomplete pick renders no confirmation dialog',()=>{
 const swap={decision_token:token,ability_type:'Swap',peek_candidates:[],spy_candidates:[],
  swap_own_candidates:[{owner_account_id:me,position:0,face_up:false}],
  swap_other_candidates:[{owner_account_id:bob,position:0,face_up:false}]};
 const partial=state({
  context:context({decision_type:'ChooseAbilityTarget',legal_actions:['Swap','EndAbility'],ability_targets:swap}),
  abilitySelection:{type:'Swap',ownPosition:0,otherOwnerAccountId:null,otherPosition:null}
 });
 assert.ok(!realGameMarkup(partial).includes('data-real-game-pick'));
 assert.ok(abilityPickComplete(swap,{type:'Swap',ownPosition:0,otherOwnerAccountId:bob,otherPosition:1}));
 assert.ok(!abilityPickComplete(swap,{type:'Swap',ownPosition:0}));
 assert.ok(!abilityPickComplete(swap,{type:'Peek',position:1}));
});

test('Swap marks the picked own and opponent cards apart from other candidates',()=>{
 const swap={decision_token:token,ability_type:'Swap',peek_candidates:[],spy_candidates:[],
  swap_own_candidates:[{owner_account_id:me,position:0,face_up:false},{owner_account_id:me,position:1,face_up:false}],
  swap_other_candidates:[{owner_account_id:bob,position:0,face_up:false},{owner_account_id:bob,position:1,face_up:false}]};
 const base=()=>state({context:context({
  decision_type:'ChooseAbilityTarget',legal_actions:['Swap','EndAbility'],ability_targets:swap})});
 const card=(html,action)=>{
  const start=html.indexOf('data-action="'+action+'"');
  return start<0?'':html.slice(html.lastIndexOf('<button',start),html.indexOf('</button>',start)+9);
 };
 const ownOnly=realGameMarkup({...base(),abilitySelection:{type:'Swap',ownPosition:1}});
 const ownCard=card(ownOnly,'realAbilitySwapOwn:1');
 assert.match(ownCard,/class="[^"]*\bselected-own\b/);
 assert.match(ownCard,/>己<\/span>/);
 assert.match(ownCard,/aria-pressed="true"/);
 assert.match(ownCard,/aria-label="[^"]*已选中为交换目标/);
 assert.doesNotMatch(card(ownOnly,'realAbilitySwapOwn:0'),/selected/);
 assert.match(ownOnly.slice(ownOnly.indexOf('class="seat-strip"')),/已选 自己第 2 张，再选对方一张/);

 const otherOnly=realGameMarkup({...base(),abilitySelection:{type:'Swap',otherOwnerAccountId:bob,otherPosition:1}});
 const otherCard=card(otherOnly,'realAbilitySwapOther:'+bob+':1');
 assert.match(otherCard,/class="[^"]*\bselected-other\b/);
 assert.match(otherCard,/>对<\/span>/);
 assert.match(otherOnly.slice(otherOnly.indexOf('class="seat-strip"')),/已选 Bob 第 2 张，再选自己一张/);

 const both=realGameMarkup({...base(),abilitySelection:{type:'Swap',ownPosition:0,otherOwnerAccountId:bob,otherPosition:1}});
 assert.match(card(both,'realAbilitySwapOwn:0'),/\bselected-own\b/);
 assert.match(card(both,'realAbilitySwapOther:'+bob+':1'),/\bselected-other\b/);
 assert.doesNotMatch(card(both,'realAbilitySwapOwn:1'),/selected/);
 assert.ok(both.includes('data-real-game-pick'),'a complete pick opens the confirmation dialog');
});

test('An executed swap floats a public notice and flashes both endpoints',()=>{
 const noticeView=view({
  players:[
   player(me,'Alice',0,[{position:0,face_up:true,value:13},{position:1,face_up:false}]),
   player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:true,value:7}])
  ]
 });
 const notice={actorAccountId:bob,ownPosition:1,otherOwnerAccountId:me,otherPosition:0,
  revision:9,expiresAt:0};
 const html=realGameMarkup(state({view:noticeView,swapNotice:notice}));
 const bar=(html.match(/<div class="swap-notice"[^>]*>([\s\S]*?)<\/div>/)||[])[1]||'';
 assert.ok(bar.includes('Bob 与 你 交换了牌'));
 assert.ok(bar.includes('Bob 第 2 张 ↔ 你 第 1 张'));
 assert.ok(html.indexOf('swap-notice')<html.indexOf('class="game-felt"'),
  'the notice floats at the table edge, not in the document flow');
 assert.ok(!html.includes('table-status'),'no in-flow bar that would move the table');
 const card=(html,value)=>{
  const at=html.indexOf('>'+value+'<');
  return at<0?'':html.slice(html.lastIndexOf('<button',at),html.indexOf('</button>',at)+9);
 };
 assert.match(card(html,13),/swap-flash/,'my swapped card pulses');
 assert.match(card(html,7),/swap-flash/,"Bob's swapped card pulses");
 assert.equal((html.match(/swap-flash/g)||[]).length,2,'only the two endpoints pulse');
 const actorHtml=realGameMarkup(state({view:noticeView,
  swapNotice:{...notice,actorAccountId:me,ownPosition:0,otherOwnerAccountId:bob,otherPosition:1}}));
 assert.ok(actorHtml.includes('你 与 Bob 交换了牌 · 你 第 1 张 ↔ Bob 第 2 张'));
});

test('HandleReplacePlacement asks through a dialog and keeps no rail',()=>{
 const position=realGameMarkup(state({
  context:context({
   decision_type:'HandleReplacePlacement',legal_actions:['CompleteReplacePlacement'],
   replace_targets:[],replace_placement:{decision_token:token,task:'ChooseNewCardPosition',candidate_positions:[0,1]}
  })
 }));
 const strip=position.slice(position.indexOf('class="seat-strip"'),position.indexOf('class="self-name"'));
 assert.ok(strip.includes('完成放置'));
 assert.ok(position.includes('data-real-game-placement'));
 assert.ok(position.includes('放在第 1 张'));
 assert.ok(position.includes('data-action="realGamePlacementPosition:1"'));
 assert.ok(position.includes('稍后决定'));
 const side=realGameMarkup(state({
  context:context({
   decision_type:'HandleReplacePlacement',legal_actions:['CompleteReplacePlacement'],replace_targets:[],
   replace_placement:{decision_token:token,task:'ChooseMainCardSide',candidate_positions:[],main_card_side:null}
  })
 }));
 assert.ok(side.includes('data-action="realGamePlacementSide:Left"'));
 assert.ok(side.includes('data-action="realGamePlacementSide:Right"'));
 assert.ok(!position.includes('command-rail')&&!side.includes('command-rail'));
});

test('Status lines above the table carry settlement and failure without a pending banner',()=>{
 const settling=realGameMarkup(state({
  view:view({phase:'Settling',active_turn:null}),context:null,turnRemainingSeconds:null
 }));
 assert.ok(settling.includes('轮次结算中'));
 const pending=realGameMarkup(state({command:{kind:'draw'}}));
 assert.ok(!pending.includes('正在等待服务器确认操作…'));
 assert.ok(!pending.includes('notice-pending'));
 const failed=realGameMarkup(state({error:'该操作已不被当前阶段允许。'}));
 assert.ok(failed.includes('notice-error'));
 assert.ok(failed.includes('该操作已不被当前阶段允许。'));
 const unknown=realGameMarkup(state({outcomeUnknown:true,error:'操作结果未知'}));
 assert.ok(unknown.includes('data-action="realGameRetry"'));
 const noContext=realGameMarkup(state({context:null}));
 assert.ok(noContext.includes('正在从服务器获取你的合法操作。'));
 assert.ok(!settling.includes('command-rail')&&!failed.includes('real-table-bottom'));
});

test('Discard pile top face labels the matching ability only for 7–12',()=>{
 const spy=realGameMarkup(state({view:view({discard_pile:{card_count:2,top_card_value:9}})}));
 assert.ok(spy.includes('discard-ability'));
 assert.ok(spy.includes('>Spy</span></button>'));
 assert.ok(spy.includes('aria-label="弃牌堆顶牌：9，Spy（看对手）'));
 assert.ok(spy.includes('title="Spy：秘密查看其他玩家 1 张背面牌"'));
 const plain=realGameMarkup(state({view:view({discard_pile:{card_count:2,top_card_value:13}})}));
 assert.ok(!plain.includes('discard-ability'));
 assert.ok(plain.includes('aria-label="弃牌堆顶牌：13'));
});
test('The initial-peek strip counts views and offers only ending the window',()=>{
 const initial=view({phase:'InitialPeek',active_turn:null,initial_peek_deadline_at:deadline,
  players:[
   {...player(me,'Alice',0,[{position:0,face_up:false},{position:1,face_up:false}]),
    initial_peek_completed:false,initial_peek_confirmed_positions:[]},
   player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:false}])
  ]});
 const html=realGameMarkup(state({
  view:initial,context:null,privateCards:new Map([[0,11]]),peekAllowed:true,
  remainingSeconds:30,turnRemainingSeconds:null,acceptedPositions:new Set([0])
 }));
 const strip=html.slice(html.indexOf('class="seat-strip"'),html.indexOf('class="self-name"'));
 assert.ok(strip.includes('已查看 1 / 2'));
 assert.ok(strip.includes('data-action="realGameEnd"'));
 assert.ok(!strip.includes('>11<'),'the strip never repeats a private value');
 assert.ok(!html.includes('command-rail'));
 assert.ok(!html.includes('felt-notice'));
});

test('Ending the initial peek reports in the anchored strip without a server notice bar',()=>{
 const initial=view({phase:'InitialPeek',active_turn:null,initial_peek_deadline_at:deadline,
  players:[
   {...player(me,'Alice',0,[{position:0,face_up:false},{position:1,face_up:false}]),
    initial_peek_completed:false,initial_peek_confirmed_positions:[]},
   player(bob,'Bob',1,[{position:0,face_up:false},{position:1,face_up:false}])
  ]});
 const html=realGameMarkup(state({
  view:initial,context:null,peekAllowed:false,remainingSeconds:30,turnRemainingSeconds:null,
  command:{scope:'initial',kind:'end',position:null,requestId:token,unknown:false}
 }));
 const strip=html.slice(html.indexOf('class="seat-strip"'),html.indexOf('class="self-name"'));
 assert.ok(strip.includes('正在结束初始查看…'));
 assert.ok(strip.includes('结束中…'));
 assert.ok(!strip.includes('服务器'));
 assert.ok(!html.includes('table-status'),'no top notice bar while the end command is in flight');
 assert.ok(!html.includes('notice-pending'));
});

test('FinalTurns shows a floating banner at the table edge and keeps the CABO slot disabled',()=>{
 const final=view({phase:'FinalTurns',cabo_caller_account_id:bob,
  final_turns_remaining_account_ids:[me]});
 const html=realGameMarkup(state({
  view:final,
  context:context({legal_actions:['DrawFromDrawPile','TakeFromDiscardPile']})
 }));
 const banner=(html.match(/<div class="final-turn-banner"[^>]*>([\s\S]*?)<\/div>/)||[])[1]||'';
 assert.ok(banner.includes('最后行动阶段'));
 assert.ok(banner.includes('CABO 呼叫者：Bob'));
 assert.ok(banner.includes('剩余最后行动：Alice'));
 assert.ok(html.indexOf('final-turn-banner')<html.indexOf('class="game-felt"'),
  'the banner is anchored at the table edge, not in the header flow');
 assert.ok(!html.includes('table-status'),'no in-flow notice bar above the table');
 assert.ok(!html.includes('cabo-status'),'the notice does not reuse the CABO slot');
 const slot=(html.match(/<button[^>]*data-action="realGameCallCabo"[^>]*>/)||[''])[0];
 assert.ok(slot.includes('disabled'),'the slot stays in place but cannot be called again');
 assert.ok(slot.includes('class="quiet small cabo-action"'));
 assert.ok(html.includes('data-action="realGameDraw"'));
});

function intermissionView(overrides={}){
 return view({phase:'RoundIntermission',active_turn:null,ready_deadline_at:deadline,
  draw_pile:{card_count:0},discard_pile:{card_count:0,top_card_value:null},
  players:[
   player(me,'Alice',0,[]),
   {...player(bob,'Bob',1,[]),next_round_ready:true}
  ],...overrides});
}
test('RoundIntermission replaces the felt with a passive waiting state',()=>{
 const html=realGameMarkup(state({
  view:intermissionView(),context:null,turnRemainingSeconds:null,
  readyRemainingSeconds:31
 }));
 assert.ok(html.includes('尚未确认返回牌桌'));
 assert.ok(html.includes('打开「更多 → 查看结果」'));
 assert.ok(html.includes('等待下一轮'),'the phase chip names the intermission');
 assert.ok(html.includes('data-real-game-ready-timer'));
 assert.ok(html.includes('已返回 1 / 2'));
 assert.ok(!html.includes('data-action="realGameReady"'),'no ready-to-next-round button exists');
 assert.ok(html.includes('intermission-wait'));
 assert.ok(!html.includes('intermission-panel'),'the dialog-style waiting card is gone');
 assert.ok(!html.includes('class="game-felt"'),'no empty table is rendered');
 assert.ok(!html.includes('realGameDraw'));
 assert.ok(!html.includes('data-action="realGameCallCabo"'));
});
test('An already-ready player just waits, without any ready action or card',()=>{
 const html=realGameMarkup(state({
  view:intermissionView({players:[
   {...player(me,'Alice',0,[]),next_round_ready:true},
   player(bob,'Bob',1,[])
  ]}),
  context:null,turnRemainingSeconds:null,readyRemainingSeconds:12
 }));
 assert.ok(html.includes('已返回牌桌，等待其他玩家'));
 assert.ok(html.includes('等待：Bob'));
 assert.ok(!html.includes('data-action="realGameReady"'));
 assert.ok(!html.includes('intermission-panel'));
 assert.ok(html.includes('已返回 1 / 2'));
});
test('A pending or expired confirmation still shows no ready button',()=>{
 const pending=realGameMarkup(state({
  view:intermissionView(),context:null,turnRemainingSeconds:null,readyRemainingSeconds:20,
  command:{scope:'game',action:'readyNextRound'}
 }));
 assert.ok(!pending.includes('data-action="realGameReady"'));
 assert.ok(pending.includes('intermission-wait'));
 const expired=realGameMarkup(state({
  view:intermissionView(),context:null,turnRemainingSeconds:null,readyRemainingSeconds:0
 }));
 assert.ok(!expired.includes('data-action="realGameReady"'));
 assert.ok(expired.includes('intermission-wait'));
});

test('ObserveAbilityReveal pops the private value as a dialog that can end viewing',()=>{
 const observe=context({
  decision_type:'ObserveAbilityReveal',legal_actions:['EndAbility'],replace_targets:[],
  ability_reveal:{decision_token:token,ability_type:'Spy',
   target_owner_account_id:bob,target_position:0,ability_deadline_at:deadline}
 });
 const html=realGameMarkup(state({
  context:observe,abilityRemainingSeconds:12,
  abilityReveal:{value:6,deadlineMs:Date.parse(deadline)}
 }));
 assert.ok(html.includes('data-real-game-reveal'));
 assert.ok(html.includes('role="dialog"'));
 assert.ok(html.includes('Spy 查看结果'));
 assert.ok(html.includes('<span class="drawn-card-number">6</span>'));
 assert.ok(html.includes('Bob · 第 1 张牌'));
 assert.ok(html.includes('结束查看'));
 assert.ok(html.includes('data-action="realGameEndAbility"'));
 assert.ok(html.includes('data-action="realGameViewReveal"'),'the strip can reopen a dismissed reveal');
 assert.ok(!html.includes('secret-card'));
 const dialog=html.slice(html.indexOf('data-real-game-reveal'));
 assert.ok(!/aria-[a-z]+="[^"]*\b6\b/.test(dialog),'private value must not leak into ARIA attributes');
 assert.ok(!/title="[^"]*\b6\b/.test(dialog),'private value must not leak into title attributes');
});

test('ObserveAbilityReveal without a loaded value shows a pending dialog, not a fake card',()=>{
 const observe=context({
  decision_type:'ObserveAbilityReveal',legal_actions:['EndAbility'],replace_targets:[],
  ability_reveal:{decision_token:token,ability_type:'Peek',
   target_owner_account_id:me,target_position:1,ability_deadline_at:deadline}
 });
 const html=realGameMarkup(state({context:observe,abilityRemainingSeconds:9,abilityReveal:null}));
 assert.ok(html.includes('data-real-game-reveal'));
 assert.ok(html.includes('正在读取私人查看结果'));
 assert.ok(!html.includes('drawn-card-number'));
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
 const winnerRows=html.match(/winner-tag/g)||[];
 assert.equal(winnerRows.length,1,'the settlement marks the game winner exactly once');
});

test('Terminal result offers returning to the room; in-progress result returns to the table',()=>{
 const completed=realGameMarkup(state({
  view:null,showResult:true,terminal:true,result:result()
 }));
 assert.ok(completed.includes('返回房间'));
 assert.ok(completed.includes('data-action="realGameBackToRoom"'));
 assert.ok(completed.includes('data-action="realGameBack"'));
 assert.ok(!completed.includes('class="connection"'),'the settlement header drops the socket status');
 assert.ok(!completed.includes('未连接')&&!completed.includes('已连接'));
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
 assert.ok(!aborted.includes('winner-tag'),'no winner tag without a winner');
 const playing=realGameMarkup(state({
  view:view(),showResult:true,terminal:false,
  result:result({state:'Playing',completed_at:null,active_round_number:2,
   winner_account_ids:[],latest_completed_round:null,previous_rounds:[]})
 }));
 assert.ok(playing.includes('对局仍在进行'));
 assert.ok(playing.includes('尚未结束'));
 assert.ok(playing.includes('返回对局'));
});

test('Round settlement popup shows the completed round scores and returns to the ready table',()=>{
 const playing=result({state:'Playing',completed_at:null,active_round_number:3,
  winner_account_ids:[]});
 const html=realGameMarkup(state({
  view:view(),showResult:true,terminal:false,roundPopup:true,result:playing
 }));
 assert.ok(html.includes('轮次结算'));
 assert.ok(html.includes('第 2 轮结束'));
 assert.ok(html.includes('本轮得分已结算'));
 assert.ok(html.includes('第 3 轮开始'),'the popup explains the round starts after confirmation');
 assert.ok(html.includes('返回牌桌'));
 assert.ok(html.includes('class="primary" data-action="realGameCloseResult"'));
 assert.ok(html.includes('第 2 轮结算'));
 assert.ok(html.includes('本轮得分'));
 assert.ok(!html.includes('对局仍在进行'));
 assert.ok(!html.includes('winner-tag'),'a mid-game round popup has no game winner');
});

test('Round settlement is score rows, not stacked score tables',()=>{
 const html=realGameMarkup(state({
  view:view(),showResult:true,terminal:false,roundPopup:true,
  result:result({state:'Playing',completed_at:null,active_round_number:3,winner_account_ids:[]})
 }));
 assert.ok(html.includes('class="score-list"'));
 assert.ok(html.includes('score-row'));
 assert.ok(html.includes('手牌和'));
 assert.ok(html.includes('1: 3'),'final hand stays readable per card');
 assert.ok(html.includes('CABO 成功'));
 assert.ok(html.includes('分数重置已使用'));
 assert.ok(!html.includes('result-table'),'the wide nine-column table is gone');
 assert.ok(!html.includes('玩家总分'),'cumulative totals are folded into the round rows');
 assert.ok(html.includes('<details class="result-panel result-history">'));
 assert.ok(html.includes('历史轮次'));
 assert.ok(html.includes('共 1 轮'));
 const noRound=realGameMarkup(state({
  view:view(),showResult:true,terminal:false,
  result:result({state:'Playing',completed_at:null,active_round_number:2,winner_account_ids:[],
   latest_completed_round:null,previous_rounds:[]})
 }));
 assert.ok(noRound.includes('玩家总分'),'without a completed round the totals stay visible');
 assert.ok(noRound.includes('score-list'));
 assert.ok(!noRound.includes('result-table'));
 assert.ok(!noRound.includes('result-history'));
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
