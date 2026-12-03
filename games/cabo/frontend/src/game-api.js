/** Server-authoritative Game HTTP transport. No UI or secret storage. */
import {getAuthApiBaseUrl} from './auth-api.js';
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const obj=x=>!!x&&typeof x==='object'&&!Array.isArray(x);
const uuid=x=>typeof x==='string'&&UUID.test(x);
const date=x=>typeof x==='string'&&Number.isFinite(Date.parse(x));
const integer=x=>Number.isInteger(x);
const nonNegative=x=>integer(x)&&x>=0;
const cardValue=x=>integer(x)&&x>=0&&x<=13;
const oneOf=(x,values)=>values.includes(x);
const listOf=(x,fn,min=0,max=Infinity)=>Array.isArray(x)&&x.length>=min&&x.length<=max&&x.every(fn);
const PHASES=['RoundIntermission','InitialPeek','PlayerTurn','FinalTurns','Settling'];
const DECISION_TYPES=['ChooseAction','HandleMainCard','HandleReplacePlacement','ChooseAbilityTarget','ObserveAbilityReveal'];
const LEGAL_ACTIONS=[
 'DrawFromDrawPile','TakeFromDiscardPile','CallCabo','DiscardDrawPileCard','SingleCardReplace',
 'MultiCardReplace','ChooseNewCardPosition','ChooseMainCardSide','ChoosePenaltyCardSide','UsePeek',
 'UseSpy','UseSwap','ConfirmPeekTarget','ConfirmSpyTarget','ConfirmSwapTargets','EndAbility','UndoAbilityDiscard'
];
const ABILITIES=['Peek','Spy','Swap'];
const SIDES=['Left','Right'];
export class GameApiError extends Error {
 constructor(message,status=0,code='GAME_API_ERROR',outcomeUnknown=false){
  super(message);this.name='GameApiError';this.status=status;this.code=code;this.outcomeUnknown=outcomeUnknown;
 }
}
function validCard(c){
 return obj(c)&&nonNegative(c.position)&&
  (c.face_up===false&&!Object.hasOwn(c,'value')||
   c.face_up===true&&cardValue(c.value));
}
function validTarget(t){
 return obj(t)&&uuid(t.owner_account_id)&&nonNegative(t.position)&&typeof t.face_up==='boolean';
}
function validPlayer(p,version){
 return obj(p)&&uuid(p.account_id)&&typeof p.username==='string'&&
  integer(p.seat_index)&&p.seat_index>=0&&p.seat_index<=3&&
  typeof p.initial_peek_completed==='boolean'&&
  (version<2||typeof p.next_round_ready==='boolean')&&
  (p.next_round_ready===undefined||typeof p.next_round_ready==='boolean')&&
  listOf(p.initial_peek_confirmed_positions,n=>integer(n)&&n>=0&&n<=3,0,2)&&
  listOf(p.hand_cards,validCard);
}
function validActiveTurn(t){
 return obj(t)&&uuid(t.id)&&integer(t.turn_number)&&t.turn_number>0&&
  uuid(t.acting_account_id)&&date(t.started_at)&&date(t.deadline_at);
}
function validPublicAbility(a){
 return obj(a)&&oneOf(a.ability_type,['Peek','Spy'])&&
  uuid(a.target_owner_account_id)&&nonNegative(a.target_position);
}
function validGame(v,id){
 return obj(v)&&uuid(v.id)&&v.id.toLowerCase()===id.toLowerCase()&&uuid(v.room_id)&&
  v.state==='Playing'&&oneOf(v.phase,PHASES)&&
  integer(v.schema_version)&&v.schema_version>=1&&v.schema_version<=3&&
  (v.schema_version>=2||v.phase!=='RoundIntermission')&&
  uuid(v.viewer_account_id)&&integer(v.state_revision)&&v.state_revision>=0&&
  date(v.server_time)&&listOf(v.players,p=>validPlayer(p,v.schema_version),2,4)&&
  new Set(v.players.map(p=>p.account_id)).size===v.players.length&&
  v.players.some(p=>p.account_id===v.viewer_account_id)&&
  obj(v.draw_pile)&&nonNegative(v.draw_pile.card_count)&&
  obj(v.discard_pile)&&nonNegative(v.discard_pile.card_count)&&
  (v.discard_pile.top_card_value===null||cardValue(v.discard_pile.top_card_value))&&
  (v.discard_pile.card_count===0)=== (v.discard_pile.top_card_value===null)&&
  (v.initial_peek_deadline_at===null||date(v.initial_peek_deadline_at))&&
  (v.phase!=='InitialPeek'||date(v.initial_peek_deadline_at))&&
  (v.phase!=='RoundIntermission'||
   (v.active_turn===null&&v.initial_peek_deadline_at===null&&date(v.ready_deadline_at)))&&
  (v.schema_version<2?
   (v.ready_deadline_at===undefined||v.ready_deadline_at===null):
   (v.ready_deadline_at===null||date(v.ready_deadline_at)))&&
  (v.active_ability===null||validPublicAbility(v.active_ability))&&
  (v.cabo_caller_account_id===null||uuid(v.cabo_caller_account_id))&&
  listOf(v.final_turns_remaining_account_ids,uuid)&&
  ((v.phase==='PlayerTurn'||v.phase==='FinalTurns')?validActiveTurn(v.active_turn):v.active_turn===null)&&
  (v.schema_version<3?
   (v.decision_context===undefined||v.decision_context===null||validDecisionContext(v.decision_context,v.id)):
   (v.decision_context===null||(validDecisionContext(v.decision_context,v.id)&&
    v.active_turn!==null&&v.active_turn.acting_account_id===v.viewer_account_id)));
}
function validPrivate(v,id){
 return obj(v)&&uuid(v.game_session_id)&&v.game_session_id.toLowerCase()===id.toLowerCase()&&
  uuid(v.account_id)&&integer(v.remaining_peek_count)&&v.remaining_peek_count>=0&&v.remaining_peek_count<=2&&
  date(v.deadline_at)&&date(v.server_time)&&listOf(v.revealed_cards,c=>
   obj(c)&&integer(c.position)&&c.position>=0&&c.position<=3&&cardValue(c.value),0,2);
}
function validCurrentActionPrivate(v){
 return obj(v)&&cardValue(v.value);
}
function validMainCard(c){
 return c===null||(obj(c)&&
  (c.source==='DrawPile'&&!Object.hasOwn(c,'value')||
   c.source==='DiscardPile'&&cardValue(c.value)));
}
function validReplacePlacement(p){
 if(p===null)return false;
 if(!obj(p)||!uuid(p.decision_token)||!oneOf(p.task,['ChooseNewCardPosition','ChooseMainCardSide','ChoosePenaltyCardSide'])||
    !listOf(p.candidate_positions,nonNegative)||
    (p.main_card_side!==null&&!oneOf(p.main_card_side,SIDES)))return false;
 if(p.task==='ChooseNewCardPosition')return p.candidate_positions.length>0&&p.main_card_side===null;
 if(p.task==='ChooseMainCardSide')return p.main_card_side===null;
 return p.main_card_side!==null;
}
function validAbilityTargets(a){
 return obj(a)&&uuid(a.decision_token)&&oneOf(a.ability_type,ABILITIES)&&date(a.ability_deadline_at)&&
  listOf(a.peek_candidates,validTarget)&&listOf(a.spy_candidates,validTarget)&&
  listOf(a.swap_own_candidates,validTarget)&&listOf(a.swap_other_candidates,validTarget);
}
function validAbilityRevealContext(a){
 return obj(a)&&uuid(a.decision_token)&&oneOf(a.ability_type,['Peek','Spy'])&&
  uuid(a.target_owner_account_id)&&nonNegative(a.target_position)&&date(a.ability_deadline_at);
}
function validDecisionContext(v,id){
 if(!obj(v)||!uuid(v.game_session_id)||v.game_session_id.toLowerCase()!==id.toLowerCase()||
    !integer(v.round_number)||v.round_number<1||!uuid(v.turn_id)||
    !integer(v.turn_number)||v.turn_number<1||!uuid(v.account_id)||
    !oneOf(v.decision_type,DECISION_TYPES)||
    !listOf(v.legal_actions,a=>oneOf(a,LEGAL_ACTIONS))||
    !listOf(v.replace_targets,validTarget)||
    !validMainCard(v.main_card)||
    !(v.replace_placement===null||validReplacePlacement(v.replace_placement))||
    !(v.ability_targets===null||validAbilityTargets(v.ability_targets))||
    !(v.ability_reveal===null||validAbilityRevealContext(v.ability_reveal))||
    !date(v.deadline_at)||!date(v.server_time)||!integer(v.state_revision)||v.state_revision<0||
    !integer(v.schema_version)||v.schema_version!==1)return false;
 const has=a=>v.legal_actions.includes(a);
 if(v.decision_type==='ChooseAction')return v.main_card===null&&v.replace_placement===null&&
  v.ability_targets===null&&v.ability_reveal===null&&
  (has('DrawFromDrawPile')||has('TakeFromDiscardPile')||has('CallCabo'));
 if(v.decision_type==='HandleMainCard')return v.main_card!==null&&v.replace_placement===null&&
  v.ability_targets===null&&v.ability_reveal===null&&v.replace_targets.length>0;
 if(v.decision_type==='HandleReplacePlacement')return v.main_card!==null&&v.replace_placement!==null&&
  v.ability_targets===null&&v.ability_reveal===null;
 if(v.decision_type==='ChooseAbilityTarget')return v.main_card===null&&v.replace_placement===null&&
  v.ability_targets!==null&&v.ability_reveal===null;
 return v.main_card===null&&v.replace_placement===null&&v.ability_targets===null&&
  v.ability_reveal!==null&&v.legal_actions.length===1&&v.legal_actions[0]==='EndAbility';
}
function validAbilityReveal(v,id){
 return obj(v)&&uuid(v.game_session_id)&&v.game_session_id.toLowerCase()===id.toLowerCase()&&
  integer(v.round_number)&&v.round_number>=1&&uuid(v.turn_id)&&integer(v.turn_number)&&v.turn_number>0&&
  uuid(v.account_id)&&oneOf(v.ability_type,['Peek','Spy'])&&uuid(v.target_owner_account_id)&&
  nonNegative(v.target_position)&&cardValue(v.value)&&date(v.reveal_deadline_at)&&date(v.server_time)&&
  integer(v.state_revision)&&v.state_revision>=0;
}
function validRoundCard(c){
 return obj(c)&&nonNegative(c.position)&&cardValue(c.value);
}
function validRoundPlayer(p){
 return obj(p)&&uuid(p.account_id)&&typeof p.username==='string'&&
  integer(p.seat_index)&&p.seat_index>=0&&p.seat_index<=3&&
  listOf(p.final_hand_cards,validRoundCard)&&
  nonNegative(p.hand_sum)&&nonNegative(p.round_score)&&nonNegative(p.extra_penalty_points)&&
  typeof p.is_cabo_caller==='boolean'&&(p.cabo_success===null||typeof p.cabo_success==='boolean')&&
  typeof p.is_kamikaze==='boolean'&&nonNegative(p.game_total_after)&&typeof p.reset_applied==='boolean';
}
function validRoundResult(r,id){
 return obj(r)&&uuid(r.game_session_id)&&r.game_session_id.toLowerCase()===id.toLowerCase()&&
  integer(r.round_number)&&r.round_number>=1&&date(r.completed_at)&&
  (r.cabo_caller_account_id===null||uuid(r.cabo_caller_account_id))&&
  listOf(r.players,validRoundPlayer,2,4);
}
function validRoundSummary(r){
 return obj(r)&&integer(r.round_number)&&r.round_number>=1&&date(r.completed_at)&&
  (r.cabo_caller_account_id===null||uuid(r.cabo_caller_account_id))&&
  listOf(r.players,p=>obj(p)&&uuid(p.account_id)&&integer(p.seat_index)&&p.seat_index>=0&&p.seat_index<=3&&
   nonNegative(p.round_score),2,4);
}
function validProgress(p){
 return obj(p)&&uuid(p.account_id)&&typeof p.username==='string'&&
  integer(p.seat_index)&&p.seat_index>=0&&p.seat_index<=3&&
  nonNegative(p.game_total)&&typeof p.score_reset_used==='boolean';
}
function validResult(v,id){
 return obj(v)&&uuid(v.game_session_id)&&v.game_session_id.toLowerCase()===id.toLowerCase()&&
  oneOf(v.state,['Playing','Completed','Aborted'])&&(v.completed_at===null||date(v.completed_at))&&
  (v.active_round_number===null||integer(v.active_round_number)&&v.active_round_number>=1)&&
  (v.latest_completed_round===null||validRoundResult(v.latest_completed_round,id))&&
  listOf(v.previous_rounds,validRoundSummary)&&listOf(v.players,validProgress,2,4)&&
  listOf(v.winner_account_ids,uuid)&&(v.state==='Completed'||v.winner_account_ids.length===0)&&
  date(v.server_time);
}
function validValueResult(v){
 return obj(v)&&cardValue(v.value);
}
function validOutcome(v,kind){
 if(!obj(v)||!oneOf(v.status,['Accepted','Rejected','NotYetDetermined','IdentityConflict'])||
    typeof v.replayed!=='boolean'||!(v.reason==null||typeof v.reason==='string')||
    !(v.state_revision==null||nonNegative(v.state_revision)))return false;
 if(kind==='peek')return v.peek_result===null||(obj(v.peek_result)&&nonNegative(v.peek_result.position)&&
  v.peek_result.position<=3&&cardValue(v.peek_result.value)&&integer(v.peek_result.remaining_peek_count)&&
  v.peek_result.remaining_peek_count>=0&&v.peek_result.remaining_peek_count<=2&&date(v.peek_result.deadline_at));
 if(kind==='complete')return v.complete_result===null||(obj(v.complete_result)&&typeof v.complete_result.all_players_completed==='boolean');
 if(kind==='draw')return v.draw_pile_result===null||validValueResult(v.draw_pile_result);
 if(kind==='take')return v.discard_pile_result===null||validValueResult(v.discard_pile_result);
 if(kind==='ready')return v.ready_result===null||(obj(v.ready_result)&&typeof v.ready_result.all_players_ready==='boolean');
 return true;
}
function validChoice(c){
 if(!obj(c))return false;
 if(c.kind==='NewCardPosition')return nonNegative(c.position)&&Object.keys(c).length===2;
 if(c.kind==='MainCardSide'||c.kind==='PenaltyCardSide')return oneOf(c.side,SIDES)&&Object.keys(c).length===2;
 return false;
}
function validTargetChoice(c){
 if(!obj(c))return false;
 if(c.kind==='PeekTarget')return nonNegative(c.position)&&Object.keys(c).length===2;
 if(c.kind==='SpyTarget')return uuid(c.owner_account_id)&&nonNegative(c.position)&&Object.keys(c).length===3;
 if(c.kind==='SwapTargets')return nonNegative(c.own_position)&&uuid(c.other_owner_account_id)&&
  nonNegative(c.other_position)&&Object.keys(c).length===4;
 return false;
}
function statusMessage(status){
 return status===401?'会话失效，请重新登录。':status===403?'无权访问当前游戏。':
  status===404?'游戏或接口不存在。':status===409?'游戏状态已变化，请同步权威视图。':
  status===422?'请求参数不合法。':status>=500?'游戏服务异常，操作结果可能未知。':'游戏请求未成功。';
}
export function createGameApi({baseUrl=getAuthApiBaseUrl(),fetchImpl=globalThis.fetch}={}){
 const root=getAuthApiBaseUrl({CABO_API_BASE_URL:baseUrl});
 const check=id=>{if(!uuid(id))throw new GameApiError('GameSession ID 无效。',0,'INVALID_ID');return id;};
 async function request(id,suffix,method,kind,payload){
  id=check(id);
  const write=method!=='GET';
  let r;
  try{
   r=await fetchImpl(root+'/games/'+id+suffix,{
    method,credentials:'include',cache:'no-store',
    headers:payload?{'Accept':'application/json','Content-Type':'application/json'}:{'Accept':'application/json'},
    ...(payload?{body:JSON.stringify(payload)}:{})
   });
  }catch{
   throw new GameApiError(write?'请求结果未知，请使用原 request_id 重试。':'无法连接游戏服务。',0,'NETWORK_ERROR',write);
  }
  if(r.status!==200){
   let code='HTTP_ERROR';
   try{const body=await r.json();if(typeof body?.code==='string'&&/^[A-Z0-9_]{1,64}$/.test(body.code))code=body.code;}catch{}
   throw new GameApiError(statusMessage(r.status),r.status,code,write&&r.status>=500);
  }
  let data;
  try{data=await r.json();}catch{throw new GameApiError('游戏响应格式异常。',200,'INVALID_RESPONSE',write);}
  const valid=kind==='game'?validGame(data,id):
   kind==='private'?validPrivate(data,id):
   kind==='action-private'?validCurrentActionPrivate(data):
   kind==='context'?validDecisionContext(data,id):
   kind==='reveal'?validAbilityReveal(data,id):
   kind==='result'?validResult(data,id):
   validOutcome(data,kind);
  if(!valid)throw new GameApiError('服务器返回的游戏契约不兼容。',200,'INVALID_RESPONSE',write);
  return data;
 }
 const command=(id,requestId,suffix,kind,extra={})=>{
  if(!uuid(requestId))throw new GameApiError('请求 ID 无效。');
  return request(id,'/commands/'+suffix,'POST',kind,{request_id:requestId,...extra});
 };
 return {
  getGame:id=>request(id,'','GET','game'),
  getInitialPeekView:id=>request(id,'/initial-peek-view','GET','private'),
  getCurrentActionPrivateView:id=>request(id,'/current-action-private-view','GET','action-private'),
  getDecisionContext:id=>request(id,'/decision-context','GET','context'),
  getAbilityReveal:id=>request(id,'/ability-reveal','GET','reveal'),
  getResult:id=>request(id,'/result','GET','result'),
  // GameResult doubles as the public scoreboard while the game is live.
  getScoreboard:id=>request(id,'/result','GET','result'),
  initialPeek:(id,requestId,position)=>{
   if(!uuid(requestId)||!integer(position)||position<0||position>3)throw new GameApiError('初始查看参数无效。');
   return request(id,'/commands/initial-peek','POST','peek',{request_id:requestId,position});
  },
  completeInitialPeek:(id,requestId)=>{
   if(!uuid(requestId))throw new GameApiError('请求 ID 无效。');
   return request(id,'/commands/complete-initial-peek','POST','complete',{request_id:requestId});
  },
  drawFromDrawPile:(id,requestId)=>command(id,requestId,'draw-from-drawpile','draw'),
  takeFromDiscardPile:(id,requestId)=>command(id,requestId,'take-from-discardpile','take'),
  discardDrawPileCard:(id,requestId)=>command(id,requestId,'discard-drawpile-card','plain'),
  singleCardReplace:(id,requestId,position)=>{
   if(!nonNegative(position))throw new GameApiError('替换位置无效。');
   return command(id,requestId,'single-card-replace','plain',{position});
  },
  multiCardReplace:(id,requestId,positions)=>{
   if(!listOf(positions,nonNegative,2,4)||new Set(positions).size!==positions.length)
    throw new GameApiError('替换位置无效。');
   return command(id,requestId,'multi-card-replace','plain',{positions:[...positions]});
  },
  completeReplacePlacement:(id,requestId,decisionToken,choice)=>{
   if(!uuid(decisionToken)||!validChoice(choice))throw new GameApiError('放置参数无效。');
   return command(id,requestId,'complete-replace-placement','plain',{decision_token:decisionToken,choice});
  },
  discardDrawPileCardWithAbility:(id,requestId,ability)=>{
   if(!oneOf(ability,ABILITIES))throw new GameApiError('能力参数无效。');
   return command(id,requestId,'discard-drawpile-card-with-ability','plain',{ability});
  },
  confirmAbilityTarget:(id,requestId,decisionToken,target)=>{
   if(!uuid(decisionToken)||!validTargetChoice(target))throw new GameApiError('能力目标无效。');
   return command(id,requestId,'confirm-ability-target','plain',{decision_token:decisionToken,target});
  },
  endAbility:(id,requestId,decisionToken)=>{
   if(!uuid(decisionToken))throw new GameApiError('能力凭据无效。');
   return command(id,requestId,'end-ability','plain',{decision_token:decisionToken});
  },
  undoAbilityDiscard:(id,requestId,decisionToken)=>{
   if(!uuid(decisionToken))throw new GameApiError('能力凭据无效。');
   return command(id,requestId,'undo-ability-discard','plain',{decision_token:decisionToken});
  },
  callCabo:(id,requestId)=>command(id,requestId,'call-cabo','plain'),
  readyForNextRound:(id,requestId)=>command(id,requestId,'ready-for-next-round','ready')
 };
}
