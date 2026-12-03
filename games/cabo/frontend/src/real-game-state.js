/**
 * Real Game controller. The only persisted value is a GameSession locator.
 * Never persist or log private cards. Every restore first reauthorizes via GET.
 */
const KEY='cabo.lastRealGameId';
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ACTION_PHASES=['PlayerTurn','FinalTurns'];
const REASONS={
 GAME_ENDED:'对局已结束，正在读取结算结果。',
 INVALID_GAME_STATE:'游戏状态已变化，请同步权威视图。',
 INITIAL_PEEK_EXPIRED:'初始查看窗口已结束。',
 INITIAL_PEEK_COMPLETED:'初始查看已完成。',
 INVALID_PEEK_TARGET:'该牌当前不可查看。',
 REPEATED_PEEK:'同一张牌不能重复查看。',
 PEEK_LIMIT_EXCEEDED:'查看次数已用完。',
 REQUESTER_WRONG:'当前不是你的行动，已同步状态。',
 DRAWPILE_EXHAUSTED:'抽牌堆已耗尽，请按最新牌桌行动。',
 GAMETURN_TIMEOUT:'回合已超时，正在同步状态。',
 GAMETURN_STATE_ERROR:'回合状态已变化，请同步。',
 NO_DISCARDPILE:'弃牌堆当前不可取牌。',
 INVALID_REPLACE_TARGET:'所选牌已不可替换，请重新选择。',
 INVALID_DISCARD_SOURCE:'当前来源不能弃牌。',
 INVALID_REPLACE_TARGETS:'替换目标已失效，请重新选择。',
 REPLACE_DECISION_STALE:'替换决策已更新，请按最新选项操作。',
 INVALID_REPLACE_PLACEMENT:'该放置选项已失效，请同步。',
 INVALID_ABILITY_CARD:'该牌当前不能发动能力。',
 NO_LEGAL_ABILITY_TARGET:'当前没有可用的能力目标。',
 ABILITY_DECISION_STALE:'能力决策已更新，请重新选择。',
 INVALID_ABILITY_TARGET:'能力目标已失效，请重新选择。',
 ABILITY_WINDOW_EXPIRED:'能力窗口已结束。',
 ABILITY_UNDO_NOT_ALLOWED:'当前不能撤销本次弃牌。',
 ABILITY_UNDO_DISCARD_CHANGED:'弃牌堆已变化，不能撤销。',
 CABO_ALREADY_CALLED:'本轮已有人呼叫 CABO。',
 CABO_NOT_ALLOWED:'当前不能呼叫 CABO。',
 ROUND_INTERMISSION:'轮次尚未开始，请等待进入下一轮。'
};
const rejectionMessage=reason=>REASONS[reason]||('服务器未接受该操作'+(reason?'（'+reason+'）':'')+'，已同步。');
const commandLabel=action=>({
 draw:'抽取牌堆',take:'取弃牌堆',discard:'弃掉抽到的牌',replace:'替换手牌',
 ability:'发动能力',placement:'完成放置',confirmAbility:'确认能力目标',
 endAbility:'结束能力',undoAbility:'撤销能力弃牌',callCabo:'呼叫 CABO',
 readyNextRound:'进入下一轮'
}[action]||'操作');
const contextKey=c=>{
 if(!c)return '';
 const token=c.ability_targets?.decision_token||c.ability_reveal?.decision_token||c.replace_placement?.decision_token||'';
 return [c.turn_id,c.decision_type,token].join(':');
};
export function createRealGameState({
 api,createSocket,storage=null,getAccountId=()=>null,onChange=()=>{},onUnauthorized=()=>{},
 onAborted=()=>{},onForcedClose=()=>{},
 setTimeoutFn=globalThis.setTimeout,clearTimeoutFn=globalThis.clearTimeout,
 setIntervalFn=globalThis.setInterval,clearIntervalFn=globalThis.clearInterval
}={}){
 const state={gameId:null,view:null,privateCards:new Map(),acceptedPositions:new Set(),remaining:2,loading:false,
  error:'',wsConnected:false,command:null,outcomeUnknown:false,deadlineMs:null,remainingSeconds:null,peekAllowed:false,
  turnDeadlineMs:null,turnRemainingSeconds:null,readyDeadlineMs:null,readyRemainingSeconds:null,
  context:null,currentActionValue:null,abilityReveal:null,
  abilityDeadlineMs:null,abilityRemainingSeconds:null,replaceSelection:[],abilitySelection:null,
  swapNotice:null,scores:null,
  result:null,resultLoading:false,resultError:'',showResult:false,roundPopup:false,terminal:false};
 let generation=0,socket=null,pollTimer=null,clockTimer=null,reconnectTimer=null,reconnectAttempt=0;
 let queued=false,reading=false,privateRequest=0,actionRequest=0,resultRequest=0,scoreRequest=0,timeoutAttempts=0,offsetMs=0;
 let expectedRoomId=null,endedLocally=false,expired=false,deadlineTimer=null,actionTimer=null,handshakeTimer=null;
 let highestRevision=-1,resultRecheck=false,pendingDrawValue=null,pendingDrawTurnId=null;
 let abortedNotified=false,reconnectSuppressed=false,changeRunning=false,changeQueued=false,forcedCloseFlow=null;
 let pendingChangeRevision=-1;
 let swapNoticeTimer=null,lastSwapNoticeKey=null;
 const SWAP_NOTICE_MS=6000;
 const emit=(options)=>{state.peekAllowed=!!inWindow();onChange(state,options);};
 // "game.swapped" is a one-shot public notice, never state: it only drives a
 // transient banner, so a missed event leaves no gap to backfill.
 const showSwapNotice=n=>{
  if(state.terminal)return;
  const key=n.revision!=null?'r'+n.revision:[n.actorAccountId,n.ownPosition,n.otherOwnerAccountId,n.otherPosition].join(':');
  if(key===lastSwapNoticeKey)return;
  lastSwapNoticeKey=key;
  if(swapNoticeTimer!=null)clearTimeoutFn(swapNoticeTimer);
  state.swapNotice={...n,expiresAt:Date.now()+SWAP_NOTICE_MS};
  emit();
  swapNoticeTimer=setTimeoutFn(()=>{
   swapNoticeTimer=null;
   if(!state.swapNotice)return;
   state.swapNotice=null;emit();
  },SWAP_NOTICE_MS);
 };
 const save=id=>{try{id?storage?.setItem(KEY,id):storage?.removeItem(KEY);}catch{}};
 const closeSocket=()=>{const currentSocket=socket;socket=null;currentSocket?.close();};
 const stored=()=>{try{const id=storage?.getItem(KEY);return UUID.test(id||'')?id:null;}catch{return null;}};
 const clearPrivate=()=>{state.privateCards.clear();state.remaining=0;privateRequest++;};
 const nowServer=()=>Date.now()+offsetMs;
 const isActor=()=>!!state.context&&state.context.account_id===getAccountId()&&
  state.view?.active_turn?.acting_account_id===getAccountId();
 const inWindow=()=>state.view?.state==='Playing'&&state.view.phase==='InitialPeek'&&
  !!state.deadlineMs&&!expired&&!endedLocally&&nowServer()<state.deadlineMs&&
  state.view.viewer_account_id===getAccountId()&&state.view.players.some(p=>p.account_id===getAccountId()&&!p.initial_peek_completed);
 function clearTurnSecrets({invalidate=true}={}){
  if(invalidate)actionRequest++;
  pendingDrawValue=null;pendingDrawTurnId=null;
  state.currentActionValue=null;state.abilityReveal=null;state.abilityDeadlineMs=null;
  state.abilityRemainingSeconds=null;state.abilitySelection=null;
 }
 function clearActionContext(){
  actionRequest++;state.context=null;state.replaceSelection=[];state.abilitySelection=null;
  state.currentActionValue=null;state.abilityReveal=null;state.abilityDeadlineMs=null;state.abilityRemainingSeconds=null;
  pendingDrawValue=null;pendingDrawTurnId=null;
  if(actionTimer!=null)clearTimeoutFn(actionTimer);actionTimer=null;
 }
 function cancelTimers(){
  if(pollTimer!=null)clearTimeoutFn(pollTimer);
  if(clockTimer!=null)clearIntervalFn(clockTimer);
  if(reconnectTimer!=null)clearTimeoutFn(reconnectTimer);
  if(deadlineTimer!=null)clearTimeoutFn(deadlineTimer);
  if(actionTimer!=null)clearTimeoutFn(actionTimer);
  if(handshakeTimer!=null)clearTimeoutFn(handshakeTimer);
  pollTimer=clockTimer=reconnectTimer=deadlineTimer=actionTimer=handshakeTimer=null;
 }
 function reset({keepLocator=false}={}){
  generation++;cancelTimers();closeSocket();
  clearPrivate();resultRequest++;scoreRequest++;state.acceptedPositions.clear();state.view=null;state.loading=false;state.error='';
  state.wsConnected=false;state.command=null;state.outcomeUnknown=false;state.deadlineMs=null;
  state.remainingSeconds=null;state.turnDeadlineMs=null;state.turnRemainingSeconds=null;
  state.readyDeadlineMs=null;state.readyRemainingSeconds=null;
  state.context=null;state.currentActionValue=null;state.abilityReveal=null;state.abilityDeadlineMs=null;
  state.abilityRemainingSeconds=null;state.replaceSelection=[];state.abilitySelection=null;
  state.scores=null;
  state.result=null;state.resultLoading=false;state.resultError='';state.showResult=false;state.roundPopup=false;state.terminal=false;
  queued=false;reading=false;timeoutAttempts=0;reconnectAttempt=0;resultRecheck=false;
  expectedRoomId=null;endedLocally=false;expired=false;highestRevision=-1;pendingDrawValue=null;pendingDrawTurnId=null;
  abortedNotified=false;reconnectSuppressed=false;changeRunning=false;changeQueued=false;forcedCloseFlow=null;
  pendingChangeRevision=-1;
  if(swapNoticeTimer!=null)clearTimeoutFn(swapNoticeTimer);
  swapNoticeTimer=null;lastSwapNoticeKey=null;state.swapNotice=null;
  if(!keepLocator){state.gameId=null;save(null);}emit();
 }
 function adjustClock(serverTime,rttMs){
  // Response arrival biases the estimate toward delaying expiry, so clamp it
  // toward early hiding with a small safety margin.
  offsetMs=Date.parse(serverTime)-Date.now()+Math.max(250,rttMs);
 }
 function scheduleActionDeadline(){
  if(actionTimer!=null)clearTimeoutFn(actionTimer);
  actionTimer=null;
  if(!state.view||state.terminal)return;
  const deadlines=[state.turnDeadlineMs,state.abilityDeadlineMs].filter(d=>Number.isFinite(d));
  if(!deadlines.length)return;
  const delay=Math.max(0,Math.min(...deadlines)-nowServer());
  actionTimer=setTimeoutFn(()=>{actionTimer=null;updateClock();},Math.min(delay,2147483647));
 }
 function updateClock(){
  if(!state.view)return;
  if(state.view.phase==='InitialPeek'){
   const wasAllowed=state.peekAllowed;
   state.remainingSeconds=Math.max(0,Math.ceil((state.deadlineMs-nowServer())/1000));
   if(nowServer()>=state.deadlineMs)expired=true;
   if(!inWindow())clearPrivate();
   // A normal tick only changes the clock text; a full redraw would drop
   // keyboard focus and repeatedly rebuild the live action panel.
   emit(wasAllowed===!!inWindow()?{tick:true}:undefined);
   if(expired&&pollTimer==null&&timeoutAttempts===0)pollAfterDeadline();
   return;
  }
  if(state.view.phase==='RoundIntermission'){
   const remaining=Math.max(0,Math.ceil((state.readyDeadlineMs-nowServer())/1000));
   if(remaining!==state.readyRemainingSeconds){state.readyRemainingSeconds=remaining;emit({tick:true});}
   if(nowServer()>=state.readyDeadlineMs&&pollTimer==null)pollAfterIntermission();
   return;
  }
  if(!ACTION_PHASES.includes(state.view.phase))return;
  let tick=false,full=false;
  if(state.turnDeadlineMs!=null){
   const remaining=Math.max(0,Math.ceil((state.turnDeadlineMs-nowServer())/1000));
   if(remaining!==state.turnRemainingSeconds){state.turnRemainingSeconds=remaining;tick=true;}
   if(nowServer()>=state.turnDeadlineMs&&state.currentActionValue!==null){
    state.currentActionValue=null;pendingDrawValue=null;pendingDrawTurnId=null;
    state.error='抽到的牌查看窗口已结束，请同步最新状态。';full=true;
   }
  }
  if(state.abilityDeadlineMs!=null){
   const remaining=Math.max(0,Math.ceil((state.abilityDeadlineMs-nowServer())/1000));
   if(remaining!==state.abilityRemainingSeconds){state.abilityRemainingSeconds=remaining;tick=true;}
   if(nowServer()>=state.abilityDeadlineMs&&state.abilityReveal!==null){
    state.abilityReveal=null;state.error='能力查看窗口已结束，请同步最新状态。';full=true;
   }
  }
  if(full)emit();
  else if(tick)emit({tick:true});
 }
 function pollAfterDeadline(){
  if(pollTimer!=null)return;
  if(state.view?.phase!=='InitialPeek'||state.deadlineMs==null)return;
  if(nowServer()<state.deadlineMs){
   pollTimer=setTimeoutFn(()=>{pollTimer=null;pollAfterDeadline();},Math.min(1000,Math.max(50,state.deadlineMs-nowServer())));return;
  }
  clearPrivate();emit();
  if(timeoutAttempts>=12){state.error='等待服务器超时迁移；请点击刷新游戏状态。';emit();return;}
  const token=generation;
  const delay=timeoutAttempts<5?1500:4000;
  pollTimer=setTimeoutFn(async()=>{
   pollTimer=null;if(token!==generation||state.view?.phase!=='InitialPeek')return;
   timeoutAttempts++;
   await refresh();
   if(token===generation&&state.view?.phase==='InitialPeek')pollAfterDeadline();
  },delay);
 }
 function pollAfterIntermission(){
  if(pollTimer!=null)return;
  if(state.view?.phase!=='RoundIntermission'||state.readyDeadlineMs==null)return;
  if(nowServer()<state.readyDeadlineMs){
   pollTimer=setTimeoutFn(()=>{pollTimer=null;pollAfterIntermission();},Math.min(1000,Math.max(50,state.readyDeadlineMs-nowServer())));return;
  }
  if(timeoutAttempts>=12){state.error='等待服务器开始下一轮超时；请点击同步状态。';emit();return;}
  const token=generation;
  const delay=timeoutAttempts<5?1500:4000;
  pollTimer=setTimeoutFn(async()=>{
   pollTimer=null;if(token!==generation||state.view?.phase!=='RoundIntermission')return;
   timeoutAttempts++;
   await refresh();
   if(token===generation&&state.view?.phase==='RoundIntermission')pollAfterIntermission();
  },delay);
 }
 function scheduleReconnect(){
  if(reconnectTimer!=null||!state.gameId||state.terminal||reconnectSuppressed)return;
  const token=generation;
  const delay=Math.min(30000,1000*2**Math.min(reconnectAttempt++,5));
  reconnectTimer=setTimeoutFn(async()=>{
   reconnectTimer=null;
   if(token!==generation||!state.gameId||state.terminal||reconnectSuppressed)return;
   if(await refresh())connect();
   else if(token===generation&&state.gameId&&!state.terminal)scheduleReconnect();
  },delay);
 }
 // game.changed is only a hint: refresh() reads the authoritative view and
 // falls back to the GameResult when the game is no longer live.
 async function syncAfterChange(revision){
  if(!state.gameId||state.terminal)return;
  // Events may repeat or arrive out of order; the revision lets a hint be
  // dropped once a view at the same or a newer revision is applied.
  if(Number.isInteger(revision))pendingChangeRevision=Math.max(pendingChangeRevision,revision);
  if(changeRunning){changeQueued=true;return;}
  changeRunning=true;
  try{
   do{
    changeQueued=false;
    const token=generation,id=state.gameId;
    if(!id||!state.view||state.terminal)break;
    if(pendingChangeRevision>=0&&pendingChangeRevision<=highestRevision)break;
    await refresh();
    if(token!==generation||state.gameId!==id||state.terminal)break;
   }while(changeQueued&&state.gameId&&!state.terminal);
  }finally{changeRunning=false;}
 }
 async function handleForcedClose(){
  if(forcedCloseFlow)return forcedCloseFlow;
  forcedCloseFlow=(async()=>{
   const token=generation;
   if(state.gameId&&!state.terminal)await loadResult({silent:true,afterChange:true});
   if(token!==generation)return;
   if(!state.terminal&&state.gameId){
   await refresh();
   if(token!==generation)return;
   if(state.view&&!state.error)state.error='服务器已关闭实时连接，请手动同步对局状态。';
   emit();
  }
  onForcedClose(state.result);
  // A 1008 close is only a hint: if the authoritative reads above still show
  // a live Game and membership, the connection was dropped transiently and
  // should recover without requiring a manual sync.
  if(token===generation&&!state.terminal&&state.gameId&&state.view){
   if(state.error==='服务器已关闭实时连接，请手动同步对局状态。')state.error='';
   reconnectSuppressed=false;
   emit();
   scheduleReconnect();
  }
 })().finally(()=>{forcedCloseFlow=null;});
  return forcedCloseFlow;
 }
 function connect(){
  if(!state.gameId||!state.view||state.terminal||socket||reconnectTimer!=null||reconnectSuppressed)return;
  const id=state.gameId,token=generation;
  const current=()=>token===generation&&socket===candidate;
  const clearHandshake=()=>{if(handshakeTimer!=null)clearTimeoutFn(handshakeTimer);handshakeTimer=null;};
  const candidate=createSocket({
   onChanged:(changed,revision)=>{if(current()&&changed.toLowerCase()===id.toLowerCase()&&!state.terminal)void syncAfterChange(revision);},
   onSwapped:(changed,notice)=>{if(current()&&changed.toLowerCase()===id.toLowerCase())showSwapNotice(notice);},
   onOpen:opened=>{
    if(!current()||opened.toLowerCase()!==id.toLowerCase())return;
    clearHandshake();state.wsConnected=true;reconnectAttempt=0;emit();void (async()=>{if(await refresh()&&inWindow())void loadPrivate();})();
   },
   onClosed:(closed,code)=>{
    if(!current()||closed.toLowerCase()!==id.toLowerCase())return;
    clearHandshake();socket=null;state.wsConnected=false;clearPrivate();
    if(code===1008){
     // 1008 means the server revoked or invalidated this connection. A
     // reconnect would only repeat it, so verify the authoritative result
     // and room membership instead.
     reconnectSuppressed=true;
     if(!state.error)state.error='服务器已关闭实时连接，正在确认对局与房间状态。';
     emit();void handleForcedClose();return;
    }
    emit();void refresh();scheduleReconnect();
   }
  });
  socket=candidate;
  try{
   if(candidate.connect(id)!==true)throw Error('socket unavailable');
   if(!state.wsConnected)handshakeTimer=setTimeoutFn(()=>{
    if(!current())return;
    handshakeTimer=null;socket=null;candidate.close();
    clearPrivate();state.wsConnected=false;emit();scheduleReconnect();
   },10000);
  }catch{
   socket=null;candidate.close();scheduleReconnect();
  }
 }
 function applyInitialView(v){
  state.turnDeadlineMs=null;state.turnRemainingSeconds=null;
  state.readyDeadlineMs=null;state.readyRemainingSeconds=null;
  clearActionContext();
  state.deadlineMs=Date.parse(v.initial_peek_deadline_at);
  state.remainingSeconds=Math.max(0,Math.ceil((state.deadlineMs-nowServer())/1000));
  const me=v.players.find(p=>p.account_id===getAccountId());
  // A new round starts a fresh peek window: flags set for the previous round
  // must not keep the table in "view window unavailable" state.
  endedLocally=!!me?.initial_peek_completed;
  expired=nowServer()>=state.deadlineMs;
  if(!inWindow())clearPrivate();
  else{
   for(const pos of [...state.privateCards.keys()])
    if(!me.initial_peek_confirmed_positions.includes(pos))state.privateCards.delete(pos);
  }
  if(clockTimer==null)clockTimer=setIntervalFn(updateClock,1000);
  if(deadlineTimer!=null)clearTimeoutFn(deadlineTimer);
  if(!expired)deadlineTimer=setTimeoutFn(()=>{deadlineTimer=null;updateClock();},Math.max(0,state.deadlineMs-nowServer()));
  if(pollTimer!=null){clearTimeoutFn(pollTimer);pollTimer=null;}
  if(expired||state.remainingSeconds===0)pollAfterDeadline();
 }
 function applyIntermissionView(v){
  clearPrivate();state.acceptedPositions.clear();
  state.deadlineMs=null;state.remainingSeconds=null;
  state.turnDeadlineMs=null;state.turnRemainingSeconds=null;
  clearActionContext();
  if(deadlineTimer!=null)clearTimeoutFn(deadlineTimer);deadlineTimer=null;
  state.readyDeadlineMs=Date.parse(v.ready_deadline_at);
  state.readyRemainingSeconds=Math.max(0,Math.ceil((state.readyDeadlineMs-nowServer())/1000));
  timeoutAttempts=0;
  if(clockTimer==null)clockTimer=setIntervalFn(updateClock,1000);
  if(pollTimer!=null){clearTimeoutFn(pollTimer);pollTimer=null;}
  if(nowServer()>=state.readyDeadlineMs)pollAfterIntermission();
}
function applyTurnView(v){
  clearPrivate();state.acceptedPositions.clear();state.deadlineMs=null;state.remainingSeconds=null;
  state.readyDeadlineMs=null;state.readyRemainingSeconds=null;
  if(deadlineTimer!=null)clearTimeoutFn(deadlineTimer);deadlineTimer=null;
  const turnDeadline=Date.parse(v.active_turn?.deadline_at||'');
  state.turnDeadlineMs=Number.isFinite(turnDeadline)?turnDeadline:null;
  state.turnRemainingSeconds=state.turnDeadlineMs==null?null:Math.max(0,Math.ceil((state.turnDeadlineMs-nowServer())/1000));
  if(ACTION_PHASES.includes(v.phase)&&clockTimer==null)clockTimer=setIntervalFn(updateClock,1000);
  if(!ACTION_PHASES.includes(v.phase)&&clockTimer!=null){clearIntervalFn(clockTimer);clockTimer=null;}
  if(pollTimer!=null){clearTimeoutFn(pollTimer);pollTimer=null;}
 }
 async function loadCurrentActionPrivate(context,token,seq){
  if(token!==generation||seq!==actionRequest||state.context!==context)return false;
  try{
   const v=await api.getCurrentActionPrivateView(state.gameId);
   if(token!==generation||seq!==actionRequest||state.context!==context||state.terminal)return false;
   if(nowServer()>=state.turnDeadlineMs){clearTurnSecrets({invalidate:false});return false;}
   state.currentActionValue=v.value;return true;
  }catch(e){
   if(token!==generation||seq!==actionRequest||state.context!==context)return false;
   if(e.status===401){clearTurnSecrets({invalidate:false});onUnauthorized();}
   else if(e.status===403||e.status===409||e.code==='INVALID_RESPONSE'){
    clearTurnSecrets({invalidate:false});
    if(e.status===409||e.code==='INVALID_RESPONSE')state.error=e.message||'当前抽到的牌已不可查看。';
   }else if(state.currentActionValue===null)state.error=e.message||'无法读取当前抽到的牌。';
   return false;
  }
 }
 async function loadAbilityReveal(context,token,seq){
  if(token!==generation||seq!==actionRequest||state.context!==context)return false;
  try{
   const v=await api.getAbilityReveal(state.gameId);
   if(token!==generation||seq!==actionRequest||state.context!==context||state.terminal)return false;
   if(v.game_session_id.toLowerCase()!==state.gameId.toLowerCase()||v.account_id!==getAccountId()||
      v.turn_id!==context.turn_id||v.ability_type!==context.ability_reveal?.ability_type||
      v.target_owner_account_id!==context.ability_reveal?.target_owner_account_id||
      v.target_position!==context.ability_reveal?.target_position){
    clearTurnSecrets({invalidate:false});return false;
   }
   const deadline=Date.parse(v.reveal_deadline_at);
   if(!Number.isFinite(deadline)||nowServer()>=deadline){clearTurnSecrets({invalidate:false});return false;}
   state.abilityReveal={value:v.value,deadlineMs:deadline};state.abilityDeadlineMs=deadline;
   state.abilityRemainingSeconds=Math.max(0,Math.ceil((deadline-nowServer())/1000));
   scheduleActionDeadline();return true;
  }catch(e){
   if(token!==generation||seq!==actionRequest||state.context!==context)return false;
   if(e.status===401){clearTurnSecrets({invalidate:false});onUnauthorized();}
   else if(e.status===403||e.status===409||e.code==='INVALID_RESPONSE')clearTurnSecrets({invalidate:false});
   else state.error=e.message||'无法读取能力查看结果。';
   return false;
  }
 }
 async function syncActionState(v,token){
  const id=state.gameId,seq=++actionRequest;
  if(!ACTION_PHASES.includes(v.phase)||v.active_turn?.acting_account_id!==getAccountId()){
   clearActionContext();return false;
  }
  let context=v.decision_context;
  if(!context){
   try{
    context=await api.getDecisionContext(id);
   }catch(e){
    if(token!==generation||seq!==actionRequest)return false;
    clearActionContext();
    if(e.status===401)onUnauthorized();
    else if(e.status!==403){
     state.error=e.status===409?'行动状态已变化，请点击同步状态。':e.message||'无法读取行动选项。';
    }
    return false;
   }
   if(token!==generation||seq!==actionRequest||state.gameId!==id||state.terminal)return false;
  }
  if(context.game_session_id.toLowerCase()!==id?.toLowerCase()||context.account_id!==getAccountId()||
     context.turn_id!==v.active_turn?.id){
   clearActionContext();state.error='行动上下文已更新，请同步权威视图。';return false;
  }
  const changed=contextKey(state.context)!==contextKey(context);
  if(changed){
   state.replaceSelection=[];state.abilitySelection=null;
   state.currentActionValue=null;state.abilityReveal=null;state.abilityDeadlineMs=null;state.abilityRemainingSeconds=null;
  }
  state.context=context;
  const abilityDeadline=context.ability_targets?.ability_deadline_at||context.ability_reveal?.ability_deadline_at||null;
  state.abilityDeadlineMs=abilityDeadline?Date.parse(abilityDeadline):null;
  state.abilityRemainingSeconds=state.abilityDeadlineMs==null?null:
   Math.max(0,Math.ceil((state.abilityDeadlineMs-nowServer())/1000));
  if(context.decision_type==='HandleMainCard'&&context.main_card?.source==='DrawPile'){
   // The accepted draw response already carries the drawn value, so the
   // private view read is only needed when this client lacks it.
   if(pendingDrawValue!==null&&pendingDrawTurnId===context.turn_id){
    const value=pendingDrawValue;
    pendingDrawValue=null;pendingDrawTurnId=null;
    if(nowServer()<state.turnDeadlineMs)state.currentActionValue=value;
    else clearTurnSecrets({invalidate:false});
   }else{
    pendingDrawValue=null;pendingDrawTurnId=null;
    await loadCurrentActionPrivate(context,token,seq);
   }
  }else{
   pendingDrawValue=null;pendingDrawTurnId=null;
   if(state.currentActionValue!==null)state.currentActionValue=null;
  }
  if(context.decision_type==='ObserveAbilityReveal')await loadAbilityReveal(context,token,seq);
  else if(state.abilityReveal!==null)state.abilityReveal=null;
  scheduleActionDeadline();
  return true;
 }
 const applyScores=r=>{
 if(!Array.isArray(r?.players))return;
 state.scores=r.players.map(p=>({account_id:p.account_id,game_total:p.game_total}));
};
// Decorative read: a failure keeps the stable placeholder, and silent callers
// let the surrounding refresh render once.
async function loadScores({silent=false}={}){
 if(!state.gameId||state.terminal)return false;
 const id=state.gameId,token=generation,seq=++scoreRequest;
 try{
  const r=await api.getScoreboard(id);
  if(token!==generation||seq!==scoreRequest||state.gameId!==id||state.terminal)return false;
  applyScores(r);
  if(!silent)emit();
  return true;
 }catch{return false;}
}
async function loadResult({silent=false,afterChange=false,roundPopup=false}={}){
  if(!state.gameId)return false;
  const id=state.gameId,token=generation,seq=++resultRequest;
  if(roundPopup)state.roundPopup=true;
  if(!silent){state.showResult=true;state.resultError='';}
  state.resultLoading=true;emit();
  try{
   const r=await api.getResult(id);
   if(token!==generation||seq!==resultRequest||state.gameId!==id)return false;
   state.result=r;applyScores(r);state.resultLoading=false;state.resultError='';
   if(r.state==='Playing'){
    state.terminal=false;
    if(silent&&afterChange)return false;
    if(silent){
     if(!resultRecheck){resultRecheck=true;queued=true;state.error='对局状态已变化，正在重新同步。';emit();return false;}
     state.error='服务端报告对局仍在进行，请稍后同步。';
    }else state.showResult=true;
    emit();return false;
   }
   state.terminal=true;state.showResult=true;state.roundPopup=false;state.view=null;state.context=null;state.command=null;
   state.outcomeUnknown=false;state.resultError='';state.error='';
   clearPrivate();clearTurnSecrets({invalidate:true});clearActionContext();
   state.turnDeadlineMs=null;state.turnRemainingSeconds=null;state.deadlineMs=null;state.remainingSeconds=null;
   cancelTimers();closeSocket();state.wsConnected=false;queued=false;resultRecheck=false;
   emit();
   if(r.state==='Aborted'&&!abortedNotified){abortedNotified=true;onAborted(r);}
   return true;
  }catch(e){
   if(token!==generation||seq!==resultRequest)return false;
   state.resultLoading=false;state.resultError=e.message||'无法读取对局结果。';
   if(e.status===401){clearPrivate();onUnauthorized();}
   if(e.status===403||e.status===404||e.code==='GAME_NOT_ACCESSIBLE'){
    save(null);state.gameId=null;state.result=null;state.showResult=false;state.roundPopup=false;state.terminal=false;
    state.view=null;clearPrivate();state.error='无法访问该对局结果。';cancelTimers();closeSocket();
   }else state.showResult=true;
   emit();return false;
  }
 }
 async function refresh(){
  if(!state.gameId)return false;
  if(reading){queued=true;return false;}
  reading=true;const id=state.gameId,token=generation,startedAt=Date.now();
  try{
   const v=await api.getGame(id);
   if(token!==generation||state.gameId!==id||state.terminal)return false;
   if(v.id.toLowerCase()!==id.toLowerCase()||v.viewer_account_id!==getAccountId()||
      (expectedRoomId&&v.room_id!==expectedRoomId)){
    const e=new Error('游戏、房间或当前账号身份不一致。');e.code='INVALID_RESPONSE';throw e;
   }
   expectedRoomId=v.room_id;
   if(v.state_revision<highestRevision)return false;
   highestRevision=v.state_revision;
   adjustClock(v.server_time,Date.now()-startedAt);
   // GameView carries no round number, so a completed round is recognized by
   // the phase moving from active play back to the next round's InitialPeek.
   const previousPhase=state.view?.phase;
   state.view=v;state.error='';state.loading=false;state.resultError='';
   resultRecheck=false;
   if(state.terminal){state.terminal=false;state.result=null;state.showResult=false;state.roundPopup=false;}
   // The intermission route below loads the settlement, which carries the
   // same public progress; skip a duplicate scoreboard read there.
   if(!state.terminal&&v.state==='Playing'&&v.phase!=='RoundIntermission'&&state.scores===null)
    await loadScores({silent:true});
   // A settlement overlay belongs to the phase that showed it. Once authority
   // moves past the intermission (or the entry peek), a stale overlay must not
   // keep covering the new round.
   const leftSettlement=(previousPhase==='RoundIntermission'&&v.phase!=='RoundIntermission')||
    (previousPhase==='InitialPeek'&&v.phase!=='InitialPeek');
   if(leftSettlement&&!state.terminal&&state.showResult){
    state.showResult=false;state.roundPopup=false;
   }
   if(v.phase==='RoundIntermission'){
    applyIntermissionView(v);
    const me=v.players.find(p=>p.account_id===getAccountId());
    // Entering an intermission unconfirmed means this client has not shown the
    // settlement yet; closing that popup is the round confirmation.
    const roundEnded=previousPhase==='PlayerTurn'||previousPhase==='FinalTurns'||previousPhase==='Settling'||
     (previousPhase===undefined&&!!me&&!me.next_round_ready);
    if(roundEnded)void loadResult({roundPopup:true});
    emit();return true;
   }
   if(v.phase==='InitialPeek'){
    applyInitialView(v);
    const roundEnded=previousPhase==='PlayerTurn'||previousPhase==='FinalTurns'||previousPhase==='Settling';
    if(roundEnded)void loadResult({roundPopup:true});
    emit();return true;
   }
   applyTurnView(v);
   if(!ACTION_PHASES.includes(v.phase)){
    clearActionContext();emit();return true;
   }
   if(v.active_turn?.acting_account_id!==getAccountId()){
    clearActionContext();emit();return true;
   }
   await syncActionState(v,token);
   if(token!==generation||state.gameId!==id)return false;
   if(state.terminal){clearActionContext();return false;}
   emit();return true;
  }catch(e){
   if(token!==generation)return false;
   state.loading=false;
   if(e.status===409){
    // GET /games/{id} no longer exposes a live view once the Game is
    // Completed or Aborted. Treat every 409 as "read the result" instead of
    // surfacing a state-conflict error.
    state.error='';
    clearPrivate();clearTurnSecrets({invalidate:true});state.view=null;state.context=null;
    state.turnDeadlineMs=null;state.turnRemainingSeconds=null;
    const resultLoaded=await loadResult({silent:true});
    if(!resultLoaded&&!state.terminal&&state.resultError){state.error=state.resultError;emit();}
    return false;
   }
   if([401,403,404].includes(e?.status)||e?.code==='INVALID_RESPONSE'){
    clearPrivate();clearTurnSecrets({invalidate:true});cancelTimers();closeSocket();
    state.view=null;state.wsConnected=false;state.command=null;state.outcomeUnknown=false;state.context=null;
    if(e.status===401)onUnauthorized();
    if(e.status===403||e.status===404||e.code==='GAME_NOT_ACCESSIBLE'){save(null);state.gameId=null;}
   }
   state.error=e.message||'游戏同步失败。';emit();return false;
  }finally{
   if(token===generation){
    reading=false;
    if(queued&&!state.terminal){queued=false;void refresh();}
    else queued=false;
   }
  }
 }
 async function loadPrivate(){
  if(!inWindow()||state.command?.kind==='end')return false;
  const token=generation,seq=++privateRequest;
  try{
   const v=await api.getInitialPeekView(state.gameId);
   if(token!==generation||seq!==privateRequest||!inWindow())return false;
   if(v.game_session_id!==state.gameId||v.account_id!==getAccountId()||Date.parse(v.deadline_at)!==state.deadlineMs||
      Date.parse(v.server_time)>=state.deadlineMs){clearPrivate();emit();return false;}
   state.privateCards=new Map(v.revealed_cards.map(c=>[c.position,c.value]));
   state.remaining=v.remaining_peek_count;emit();return true;
  }catch(e){
   if(token!==generation||seq!==privateRequest)return false;
   clearPrivate();
   if(e.status===401)onUnauthorized();
   state.error=e.message||'无法恢复私人查看结果。';emit();return false;
  }
 }
 async function enter(id,roomId=null){
  if(!UUID.test(id||''))return false;
  if(state.gameId?.toLowerCase()===id.toLowerCase()&&(state.view||state.terminal)&&(!roomId||state.view?.room_id===roomId)){
   if(state.view&&!state.terminal&&state.scores===null)void loadScores();
   return true;
  }
  reset();expectedRoomId=roomId;state.gameId=id;save(id);state.loading=true;emit();
  const ok=await refresh();
  if(state.terminal)return true;
  if(!ok&&!state.view)return false;
  connect();
  if(inWindow())void loadPrivate();
  return true;
 }
 async function restore(){
  const id=stored();
  if(!id)return false;
  return enter(id);
 }
 async function runCommand(kind,position){
  if(!state.gameId||!inWindow()||state.command||state.outcomeUnknown)return false;
  const me=state.view.players.find(p=>p.account_id===getAccountId());
  if(!me||me.initial_peek_completed)return false;
  if(kind==='peek'&&(state.privateCards.has(position)||state.acceptedPositions.has(position)||me.initial_peek_confirmed_positions.includes(position)||
    new Set([...me.initial_peek_confirmed_positions,...state.acceptedPositions]).size>=2||!Number.isInteger(position)||position<0||position>3))return false;
  const command={scope:'initial',kind,position,requestId:globalThis.crypto.randomUUID(),unknown:false};
  state.command=command;state.error='';
  if(kind==='end'){endedLocally=true;clearPrivate();}
  emit();return submit(command);
 }
 function gameActionAllowed(){
  return !!state.gameId&&!!state.view&&!state.terminal&&!state.command&&!state.outcomeUnknown&&
   !!state.context&&isActor()&&(state.turnDeadlineMs==null||nowServer()<state.turnDeadlineMs);
 }
 const abilityFresh=()=>state.abilityDeadlineMs==null||nowServer()<state.abilityDeadlineMs;
 function startGameCommand(action,payload){
  if(!gameActionAllowed())return false;
  const command={scope:'game',action,payload,requestId:globalThis.crypto.randomUUID(),unknown:false};
  state.command=command;state.outcomeUnknown=false;state.error='';
  clearTurnSecrets();state.replaceSelection=[];state.abilitySelection=null;
  emit();return submitGame(command);
 }
 function draw(){return !!state.context?.legal_actions.includes('DrawFromDrawPile')&&startGameCommand('draw',{});}
 function takeDiscard(){return !!state.context?.legal_actions.includes('TakeFromDiscardPile')&&startGameCommand('take',{});}
 function discardDrawn(){
  const c=state.context;
  return !!c&&c.decision_type==='HandleMainCard'&&c.main_card?.source==='DrawPile'&&
   c.legal_actions.includes('DiscardDrawPileCard')&&startGameCommand('discard',{});
 }
 function replaceSelected(){
  const c=state.context;
  if(!c||c.decision_type!=='HandleMainCard')return false;
  const positions=[...state.replaceSelection].sort((a,b)=>a-b);
  if(positions.length===1&&c.legal_actions.includes('SingleCardReplace'))
   return startGameCommand('replace',{positions});
  if(positions.length>=2&&positions.length<=4&&c.legal_actions.includes('MultiCardReplace'))
   return startGameCommand('multiReplace',{positions});
  return false;
 }
 function useAbility(ability){
  const c=state.context;
  return !!c&&c.decision_type==='HandleMainCard'&&c.main_card?.source==='DrawPile'&&
   c.legal_actions.includes('Use'+ability)&&startGameCommand('ability',{ability});
 } function completePlacement(choice){
  const c=state.context,p=c?.replace_placement;
  if(!c||c.decision_type!=='HandleReplacePlacement'||!p)return false;
  if(p.task==='ChooseNewCardPosition'){
   if(choice?.kind!=='NewCardPosition'||!p.candidate_positions.includes(choice.position))return false;
  }else if(p.task==='ChooseMainCardSide'){
   if(choice?.kind!=='MainCardSide')return false;
  }else{
   if(choice?.kind!=='PenaltyCardSide')return false;
  }
  return startGameCommand('placement',{decisionToken:p.decision_token,choice});
 }
 function confirmAbility(){
  const c=state.context,a=c?.ability_targets,sel=state.abilitySelection;
  if(!c||c.decision_type!=='ChooseAbilityTarget'||!a||!sel||sel.type!==a.ability_type||!abilityFresh())return false;
  let target;
  if(a.ability_type==='Peek'){
   if(!a.peek_candidates.some(t=>t.position===sel.position))return false;
   target={kind:'PeekTarget',position:sel.position};
  }else if(a.ability_type==='Spy'){
   if(!a.spy_candidates.some(t=>t.owner_account_id===sel.ownerAccountId&&t.position===sel.position))return false;
   target={kind:'SpyTarget',owner_account_id:sel.ownerAccountId,position:sel.position};
  }else if(a.ability_type==='Swap'){
   if(!a.swap_own_candidates.some(t=>t.position===sel.ownPosition)||
      !a.swap_other_candidates.some(t=>t.owner_account_id===sel.otherOwnerAccountId&&t.position===sel.otherPosition))return false;
   target={kind:'SwapTargets',own_position:sel.ownPosition,
    other_owner_account_id:sel.otherOwnerAccountId,other_position:sel.otherPosition};
  }else return false;
  return startGameCommand('confirmAbility',{decisionToken:a.decision_token,target});
 }
 function endAbility(){
  const c=state.context;
  const token=c?.ability_targets?.decision_token||c?.ability_reveal?.decision_token;
  return !!c&&c.legal_actions.includes('EndAbility')&&!!token&&abilityFresh()&&
   startGameCommand('endAbility',{decisionToken:token});
 }
 function undoAbility(){
  const c=state.context,token=c?.ability_targets?.decision_token;
  return !!c&&c.legal_actions.includes('UndoAbilityDiscard')&&!!token&&abilityFresh()&&
   startGameCommand('undoAbility',{decisionToken:token});
 }
 function callCabo(){
  return !!state.context?.legal_actions.includes('CallCabo')&&startGameCommand('callCabo',{});
 }
 function readyUp(){
  if(!state.gameId||state.terminal||state.view?.phase!=='RoundIntermission'||
     state.command||state.outcomeUnknown)return false;
  const me=state.view.players.find(p=>p.account_id===getAccountId());
  if(!me||me.next_round_ready)return false;
  const command={scope:'game',action:'readyNextRound',payload:{},requestId:globalThis.crypto.randomUUID(),unknown:false};
  state.command=command;state.outcomeUnknown=false;state.error='';
  clearActionContext();
  emit();return submitGame(command);
 }
 function toggleReplace(position){
  const c=state.context;
  if(!c||c.decision_type!=='HandleMainCard'||state.command||state.outcomeUnknown||
     (state.turnDeadlineMs!=null&&nowServer()>=state.turnDeadlineMs))return false;
  if(!c.replace_targets.some(t=>t.owner_account_id===c.account_id&&t.position===position))return false;
  const selected=new Set(state.replaceSelection);
  selected.has(position)?selected.delete(position):selected.add(position);
  state.replaceSelection=[...selected].sort((a,b)=>a-b);
  emit();return true;
 }
 function clearSelection(){
  state.replaceSelection=[];state.abilitySelection=null;emit();return true;
 }
 function selectPeekTarget(position){
  const a=state.context?.ability_targets;
  if(!a||a.ability_type!=='Peek'||!abilityFresh()||state.command||state.outcomeUnknown||
     !a.peek_candidates.some(t=>t.position===position))return false;
  state.abilitySelection={type:'Peek',position};emit();return true;
 }
 function selectSpyTarget(ownerAccountId,position){
  const a=state.context?.ability_targets;
  if(!a||a.ability_type!=='Spy'||!abilityFresh()||state.command||state.outcomeUnknown||
     !a.spy_candidates.some(t=>t.owner_account_id===ownerAccountId&&t.position===position))return false;
  state.abilitySelection={type:'Spy',ownerAccountId,position};emit();return true;
 }
 function selectSwapOwn(position){
  const a=state.context?.ability_targets;
  if(!a||a.ability_type!=='Swap'||!abilityFresh()||state.command||state.outcomeUnknown||
     !a.swap_own_candidates.some(t=>t.position===position))return false;
  const previous=state.abilitySelection?.type==='Swap'?state.abilitySelection:{};
  state.abilitySelection={...previous,type:'Swap',ownPosition:position};emit();return true;
 }
 function selectSwapOther(ownerAccountId,position){
  const a=state.context?.ability_targets;
  if(!a||a.ability_type!=='Swap'||!abilityFresh()||state.command||state.outcomeUnknown||
     !a.swap_other_candidates.some(t=>t.owner_account_id===ownerAccountId&&t.position===position))return false;
  const previous=state.abilitySelection?.type==='Swap'?state.abilitySelection:{};
  state.abilitySelection={...previous,type:'Swap',otherOwnerAccountId:ownerAccountId,otherPosition:position};
  emit();return true;
 }
 function callGameApi(id,command){
  const rid=command.requestId,p=command.payload;
  switch(command.action){
   case 'draw':return api.drawFromDrawPile(id,rid);
   case 'take':return api.takeFromDiscardPile(id,rid);
   case 'discard':return api.discardDrawPileCard(id,rid);
   case 'replace':return api.singleCardReplace(id,rid,p.positions[0]);
   case 'multiReplace':return api.multiCardReplace(id,rid,p.positions);
   case 'ability':return api.discardDrawPileCardWithAbility(id,rid,p.ability);
   case 'placement':return api.completeReplacePlacement(id,rid,p.decisionToken,p.choice);
   case 'confirmAbility':return api.confirmAbilityTarget(id,rid,p.decisionToken,p.target);
   case 'endAbility':return api.endAbility(id,rid,p.decisionToken);
   case 'undoAbility':return api.undoAbilityDiscard(id,rid,p.decisionToken);
   case 'callCabo':return api.callCabo(id,rid);
   case 'readyNextRound':return api.readyForNextRound(id,rid);
   default:return Promise.reject(Object.assign(new Error('未知游戏操作。'),{status:0,code:'INVALID_COMMAND'}));
  }
 }
 async function submit(command){
  const token=generation,id=state.gameId;
  try{
   const out=command.kind==='peek'
    ?await api.initialPeek(id,command.requestId,command.position)
    :await api.completeInitialPeek(id,command.requestId);
   if(token!==generation||state.command!==command)return false;
   if(state.terminal){state.command=null;state.outcomeUnknown=false;clearPrivate();return false;}
   if(out.status==='NotYetDetermined'){
    command.unknown=true;state.outcomeUnknown=true;state.error='结果尚未确定，请用原请求 ID 重试。';emit();return false;
   }
   state.outcomeUnknown=false;
   if(out.status==='Accepted'){
    if(command.kind==='peek')state.acceptedPositions.add(command.position);
    if(command.kind==='end')clearPrivate();
    if(command.kind==='peek'&&out.peek_result&&out.peek_result.position===command.position&&
       Date.parse(out.peek_result.deadline_at)===state.deadlineMs&&inWindow())
      state.privateCards.set(command.position,out.peek_result.value);
   }else{
    if(command.kind==='end')endedLocally=false;
    state.error=out.status==='IdentityConflict'?'请求 ID 与历史操作冲突。':'请求未被服务器接受，请同步状态。';
   }
   const message=state.error;
   const applied=Number.isInteger(out.state_revision);
   if(applied)highestRevision=Math.max(highestRevision,out.state_revision);
   const settled=applied&&state.view!==null&&state.view.state_revision>=out.state_revision;
   emit();if(!settled)await refresh();
   if(token!==generation||state.command!==command)return out.status==='Accepted';
   state.command=null;if(message)state.error=message;emit();
   if(inWindow())void loadPrivate();
   return out.status==='Accepted';
  }catch(e){
   if(token!==generation||state.command!==command)return false;
   if(state.terminal){state.command=null;state.outcomeUnknown=false;clearPrivate();return false;}
   if(e.outcomeUnknown){
    command.unknown=true;state.outcomeUnknown=true;
    state.error='操作结果未知，请重试原请求，不要再次选择目标。';
   }else{
    state.command=null;state.outcomeUnknown=false;state.error=e.message||'命令失败。';
    if(command.kind==='end')endedLocally=false;
    if([401,403,404,409].includes(e.status))clearPrivate();
    if(e.status===401)onUnauthorized();
   }
   emit();void refresh();return false;
  }
 }
 async function submitGame(command){
  const token=generation,id=state.gameId;
  try{
   const out=await callGameApi(id,command);
   if(token!==generation||state.command!==command)return false;
   if(state.terminal){state.command=null;state.outcomeUnknown=false;clearTurnSecrets();return false;}
   if(out.status==='NotYetDetermined'){
    command.unknown=true;state.outcomeUnknown=true;
    state.error='结果尚未确定，请使用原请求 ID 重试。';emit();return false;
   }
   if(out.status==='IdentityConflict'){
    state.outcomeUnknown=false;state.command=null;
    state.error='请求 ID 与历史操作冲突，已停止重试并同步状态。';
    clearTurnSecrets();emit();await refresh();return false;
   }
   state.outcomeUnknown=false;
   let message='';
   if(out.status==='Accepted'){
    if(command.action==='draw'&&out.draw_pile_result){
     pendingDrawValue=out.draw_pile_result.value;pendingDrawTurnId=state.context?.turn_id??null;
    }
    state.error='';
   }else{
    message=rejectionMessage(out.reason);
    state.error=message;
   }
   // The revision the command produced is authoritative; if a game.changed
   // refresh already applied it, this response adds nothing to read.
   const applied=Number.isInteger(out.state_revision);
   if(applied)highestRevision=Math.max(highestRevision,out.state_revision);
   const settled=applied&&state.view!==null&&state.view.state_revision>=out.state_revision;
   emit();if(!settled)await refresh();
   if(token!==generation||state.command!==command)return out.status==='Accepted';
   state.command=null;if(message)state.error=message;emit();
   return out.status==='Accepted';
  }catch(e){
   if(token!==generation||state.command!==command)return false;
   if(state.terminal){state.command=null;state.outcomeUnknown=false;clearTurnSecrets();return false;}
   if(e.outcomeUnknown){
    command.unknown=true;state.outcomeUnknown=true;
    state.error='操作结果未知，请重试原请求，不要再次选择目标。';
    emit();return false;
   }
   state.command=null;state.outcomeUnknown=false;clearTurnSecrets();
   const failure=e.message||('命令“'+commandLabel(command.action)+'”失败。');
   state.error=failure;
   emit();
   if(e.status===401)onUnauthorized();
   await refresh();
   // refresh clears transient errors; keep the failure visible until the next action.
   if(token===generation&&!state.error){state.error=failure;emit();}
   return false;
  }
 }
 async function retry(){
  if(!state.command?.unknown)return false;
  const command=state.command;
  command.unknown=false;state.outcomeUnknown=false;emit();
  return command.scope==='initial'?submit(command):submitGame(command);
 }
 function onReturn(){
  if(!state.gameId)return;
  if(state.terminal||state.showResult){void loadResult({});return;}
  updateClock();
  void (async()=>{if(await refresh()){if(!socket&&!state.terminal)connect();if(inWindow())void loadPrivate();}})();
 }
 function sync(){
  if(state.terminal||state.showResult){return loadResult({});}
  return onReturn();
 }
 function openResult(){
  state.roundPopup=false;
  if(state.terminal&&state.result){state.showResult=true;emit();return true;}
  return loadResult({});
 }
 function closeResult(){
  if(state.terminal||!state.view)return false;
  // Returning to the table doubles as the round confirmation, so the last
  // player to close the settlement starts the next round immediately.
  const confirmNext=state.view.phase==='RoundIntermission'&&state.readyRemainingSeconds!==0;
  state.showResult=false;state.roundPopup=false;state.resultLoading=false;resultRequest++;emit();
  if(confirmNext)void readyUp();
  return true;
 }
 function refreshResult(){return loadResult({});}
 return {state,enter,restore,refresh,loadPrivate,peek:position=>runCommand('peek',position),
  complete:()=>runCommand('end'),retry,reset,onReturn,sync,clearPrivate,getStoredId:stored,
  draw,takeDiscard,discardDrawn,replaceSelected,useAbility,completePlacement,confirmAbility,
  endAbility,undoAbility,callCabo,readyUp,toggleReplace,clearSelection,selectPeekTarget,selectSpyTarget,
  selectSwapOwn,selectSwapOther,openResult,closeResult,refreshResult};
}
