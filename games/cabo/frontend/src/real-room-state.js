/**
 * Real Room navigation controller. The stored UUID is a locator, never proof
 * of membership. GET /rooms/current is authoritative for account recovery.
 * No Auth cookie, Account, or Room View is persisted.
 */
const KEY='cabo.lastRealRoomId';
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ROOM_CODE=/^[A-HJ-NP-Z2-9]{6}$/;
const trace=(event,roomId,extra={})=>{
  if(globalThis.CABO_DEBUG_ROOM_WS===true)
    console.info('[CABO room]',event,{room_id:roomId,...extra});
};


export function createRealRoomState({api,storage=null,onChange=()=>{},onUnauthorized=()=>{},onStarted=()=>{},onRevoked=()=>{},getAccountId=()=>null,createSocket=null,setTimeoutFn=globalThis.setTimeout,clearTimeoutFn=globalThis.clearTimeout,random=Math.random}={}) {
  const state={
    roomId:null,view:null,pending:null,error:'',errorCode:'',errorStatus:0,outcomeUnknown:false,
    joinCode:'',stale:false,quietRead:false,currentConfirmed:false
  };
  let generation=0,queuedRoomChange=false,queuedCloseVerification=false,queuedReturnVerification=false,notificationsPaused=false;
  // The app confirms a revoked membership with one modal; the callback fires at
  // most once per confirmed Room until membership is re-established.
  let revokedNotified=false;
  // Single recovery owner and at most one timeout for the current generation.
  let recovery=null;
  function isRecoveryActive(r){
    return r===recovery&&r.generation===generation&&
      r.roomId.toLowerCase()===state.roomId?.toLowerCase()&&
      state.view?.state==='Lobby'&&!notificationsPaused;
  }
  function clearRecoveryTimer(r){
    if(r?.timer!=null){clearTimeoutFn(r.timer);r.timer=null;}
  }
  function cancelRecovery(){
    clearRecoveryTimer(recovery);
    recovery=null;
  }
  function scheduleRecovery(r){
    if(!isRecoveryActive(r)||r.timer!=null||r.due)return;
    const base=Math.min(30000,1000*2**Math.min(r.attempts,5));
    const jitter=0.85+Math.max(0,Math.min(1,random()))*0.15;
    const delay=Math.min(30000,Math.round(base*jitter));
    r.attempts++;
    trace('reconnect-scheduled',r.roomId,{delay_ms:delay,attempt:r.attempts});
    r.timer=setTimeoutFn(()=>{
      r.timer=null;
      if(!isRecoveryActive(r))return;
      r.due=true;
      drainRecovery();
    },delay);
  }
  function drainRecovery(){
    const r=recovery;
    if(!r||!r.due||!isRecoveryActive(r)||state.pending||queuedRoomChange)return;
    r.due=false;
    if(r.phase==='validate'||r.phase==='postopen'){
      void readRoom(r.roomId,{silent:true,fromRecovery:true});
    }else if(r.phase==='connect'){
      r.phase='opening';
      try{
        if(socket?.reconnect(r.roomId)!==true)throw Error('socket unavailable');
        // OPEN, not constructor completion, confirms a successful connection.
        // This single handshake timeout prevents a stuck CONNECTING socket.
        if(r.phase==='opening'){
          r.timer=setTimeoutFn(()=>{
            r.timer=null;
            if(!isRecoveryActive(r)||r.phase!=='opening')return;
            socket?.close(); // Detached local close, not a server kick.
            r.phase='validate';
            trace('reconnect-handshake-timeout',r.roomId);
            scheduleRecovery(r);
          },10000);
        }
      }catch{
        if(!isRecoveryActive(r))return;
        r.phase='validate';
        trace('reconnect-connect-failed',r.roomId);
        scheduleRecovery(r);
      }
    }
  }
  function confirmedRecoveryRead(id){
    const r=recovery;
    if(!r||!isRecoveryActive(r)||r.roomId.toLowerCase()!==id.toLowerCase())return;
    if(r.phase==='postopen'){
      trace('reconnect-synced',id);
      cancelRecovery();
    }else if(r.phase==='validate'){
      r.phase='connect';
      scheduleRecovery(r);
    }
  }
  function failedRecoveryRead(error){
    const r=recovery;
    if(!r)return;
    if([401,403,404].includes(error?.status)){cancelRecovery();return;}
    if(isRecoveryActive(r)&&(r.phase==='validate'||r.phase==='postopen'))
      scheduleRecovery(r);
  }
  const socket=createSocket?.({
    onChanged:roomId=>{
      if(roomId.toLowerCase()!==state.roomId?.toLowerCase()||state.view?.state!=='Lobby'||
         notificationsPaused)return;
      queuedRoomChange=true;
      flushRoomChange();
    },
    onOpen:roomId=>{
      const r=recovery;
      if(!r||!isRecoveryActive(r)||r.phase!=='opening'||
        r.roomId.toLowerCase()!==roomId.toLowerCase())return;
      clearRecoveryTimer(r);
      r.phase='postopen';
      queuedRoomChange=true; // Always GET after reconnect OPEN.
      trace('reconnect-open',roomId);
      flushRoomChange();
    },
    onClosed:roomId=>{
      // WebSocket close (including 1008) is a signal to *verify*, not proof
      // of a kick. Only an authoritative GET may revoke Room navigation.
      const eligible=roomId.toLowerCase()===state.roomId?.toLowerCase()&&
        state.view?.state==='Lobby'&&!notificationsPaused;
      trace('close-callback',roomId,{
        eligible,paused:notificationsPaused,pending:state.pending||'none'
      });
      if(!eligible)return;
      if(!recovery||!isRecoveryActive(recovery)){
        cancelRecovery();
        recovery={roomId,generation,attempts:0,timer:null,due:false,phase:'validate'};
      }else{
        clearRecoveryTimer(recovery);
        recovery.due=false;
        recovery.phase='validate';
      }
      queuedRoomChange=true;
      queuedCloseVerification=true;
      flushRoomChange();
    }
  });
  const emit=options=>onChange(state,options);
  function reconcileRoomSocket(room){
    if(room.state!=='Lobby'){
      // Playing is an authorized Room, not a revoked Room. Its Lobby socket
      // is no longer valid; do not let any recovery timer reopen it.
      queuedRoomChange=false;queuedCloseVerification=false;
      cancelRecovery();socket?.close();
      return;
    }
    openRoomSocket(room.id);
  }
  function openRoomSocket(id){
    // During recovery only drainRecovery may create a socket, after GET 200
    // and its bounded delay. Ordinary rendering/GET must not bypass backoff.
    if(notificationsPaused||recovery||state.view?.state!=='Lobby')return;
    try{socket?.connect(id);}catch{
      trace('socket-connect-failed',id); // Deliberately omit exception details.
    }
  }
  function pauseNotifications(){
    notificationsPaused=true;queuedRoomChange=false;queuedCloseVerification=false;queuedReturnVerification=false;cancelRecovery();socket?.close();
  }
  function resumeNotifications(){
    notificationsPaused=false;
    if(state.roomId&&state.view?.state==='Lobby')openRoomSocket(state.roomId);
  }
  function verifyOnReturn(){
    // A missed WebSocket close cannot be distinguished from a healthy socket.
    // Re-check membership once when the tab/window comes back to the foreground.
    if(notificationsPaused)return false;
    if(!state.currentConfirmed||state.outcomeUnknown){void restore();return true;}
    if(!state.roomId||!state.view)return false;
    // A close recovery already owns the next authoritative validation, with
    // one bounded timer. Focus must not bypass its backoff or queue a second GET.
    if(recovery&&isRecoveryActive(recovery))return true;
    queuedRoomChange=true;
    queuedReturnVerification=true;
    flushRoomChange();
    return true;
  }
  function flushRoomChange(){
    if(state.pending||!state.roomId||!state.view||notificationsPaused)return;
    if(queuedRoomChange){
      queuedRoomChange=false;
      const fromClose=queuedCloseVerification;
      queuedCloseVerification=false;
      queuedReturnVerification=false;
      if(fromClose)trace('close-recheck-queued',state.roomId);
      void readRoom(state.roomId,{silent:true,fromClose});
      return;
    }
    drainRecovery();
  }
  const save=id=>{
    try { if(id)storage?.setItem(KEY,id);else storage?.removeItem(KEY); }
    catch { /* Private browsing / storage denied: in-memory navigation still works. */ }
  };
  const stored=()=>{
    try {
      const value=storage?.getItem(KEY);
      if(value && UUID.test(value))return value;
      if(value)save(null);
    }catch { /* Storage unavailable, no session permission inferred. */ }
    return null;
  };
  function reset({silent=false,confirmedEmpty=false,keepLocator=false}={}){
    generation++; // Invalidate any outstanding create/join/GET response.
    queuedRoomChange=false;queuedCloseVerification=false;queuedReturnVerification=false;
    cancelRecovery();socket?.close();
    if(!keepLocator)save(null);
    state.currentConfirmed=confirmedEmpty;
    state.roomId=null;state.view=null;state.pending=null;state.error='';
    state.errorCode='';state.errorStatus=0;
    state.outcomeUnknown=false;state.joinCode='';state.stale=false;state.quietRead=false;
    revokedNotified=false;
    emit(silent?{silent:true}:undefined);
  }
  function setJoinCode(value){
    state.joinCode=String(value??'').toUpperCase();
  }
  function failure(error,kind,action=null) {
    state.error=error?.message||'房间请求未完成，请稍后重试。';
    state.errorCode=typeof error?.code==='string'?error.code:'';
    state.errorStatus=Number.isInteger(error?.status)?error.status:0;
    if((error?.outcomeUnknown||error?.code==='ACCOUNT_ALREADY_INROOM') && kind!=='read'){
      state.currentConfirmed=false;
      state.outcomeUnknown=true;
      state.error+=kind==='mutation'
        ? ' 操作结果尚不能确认，请刷新房间，勿重复提交。'
        : ' 请先从其他已登录页面确认房间状态，勿直接重复创建或加入。';
    }
    if((error?.status===403 || error?.status===404) && kind!=='mutation'){
      // An authoritative GET may revoke the current Room locator. The server
      // has now confirmed the account no longer has an accessible Room, so
      // the entrance (not an unverified Room panel) is the honest destination.
      queuedRoomChange=false;queuedCloseVerification=false;queuedReturnVerification=false;cancelRecovery();socket?.close();
      trace('room-access-revoked',state.roomId,{status:error.status});
      save(null);
      state.currentConfirmed=true;
      state.roomId=null;state.view=null;state.stale=false;
      // The entrance stays clean; the app states the loss of membership once
      // in an acknowledgement dialog instead of a lingering inline error.
      state.error='';
      if(!revokedNotified){
        revokedNotified=true;
        Promise.resolve().then(onRevoked).catch(()=>{});
      }
      return true;
    }
    if(kind==='read'||kind==='mutation'){
      // Mutation conflicts / network uncertainty require a fresh GET before
      // any more writes. A kick-target 404 does not invalidate the whole Room.
      state.stale=!!state.view;
      if(kind==='mutation' && action==='kick' && error?.status===404)
        state.error+=' 请刷新房间查看最新成员。';
      if(error?.status===401){state.currentConfirmed=false;cancelRecovery();state.view=null;socket?.close();}
    }
    if(error?.status===401)Promise.resolve().then(onUnauthorized).catch(()=>{});
    return false;
  }
  async function readRoom(id,{silent=false,fromClose=false}={}) {
    if(state.pending || !UUID.test(id))return false;
    const token=generation;
    // A WebSocket notification is not a foreground operation. Keep the
    // current Room visible and do not emit intermediate loading/stale states.
    const background=silent&&!!state.view;
    let changed=false;
    state.pending='read';state.quietRead=false;
    if(fromClose)trace('close-recheck-get',id);
    if(!background){state.error='';state.stale=!!state.view;emit();}
    try{
      const room=await api.getRoom(id);
      // A socket close during an older GET requires a fresh authorization
      // check. Discard that older response before any UI mutation.
      if(token!==generation||queuedCloseVerification||queuedReturnVerification)return false;
      if(fromClose)trace('close-recheck-result',id,{status:200});
      if(room.id.toLowerCase()!==id.toLowerCase())throw Error('服务端返回的房间 ID 不一致，请重新验证。');
      changed=JSON.stringify(state.view)!==JSON.stringify(room)||!!state.error||state.stale;
      state.roomId=id;state.view=room;state.currentConfirmed=true;state.error='';state.stale=false;
      state.errorCode='';state.errorStatus=0;
      state.outcomeUnknown=false;
      revokedNotified=false;
      save(id);
      reconcileRoomSocket(room);
      confirmedRecoveryRead(id);
      return true;
    }catch(error){
      if(token===generation&&!queuedCloseVerification&&!queuedReturnVerification){
        if(fromClose)trace('close-recheck-result',id,{status:error?.status||0});
        if(!background || [401,403,404].includes(error?.status)){
          failure(error,'read');
          changed=true;
        }
        // Transient notification GET failures are silent. Preserve the last
        // confirmed view and let the existing manual refresh surface errors.
        failedRecoveryRead(error);
      }
      return false;
    }finally{
      if(token===generation){
        state.pending=null;
        if(!background || changed)emit(background?{silent:true}:undefined);
        flushRoomChange();
      }
    }
  }
  async function enter(write) {
    if(state.pending||!state.currentConfirmed||state.outcomeUnknown||state.roomId)return false;
    const token=generation;
    state.pending=write;state.error='';emit();
    let roomId=null;
    try{
      const result=write==='create'
        ? await api.createRoom()
        : await api.joinRoom(state.joinCode.trim().toUpperCase());
      if(token!==generation)return false;
      // Only an HTTP 201/200 RoomResponse supplies a genuine ID.
      roomId=result.id;
      state.roomId=roomId;save(roomId);
      // Do not emit between the write and the authoritative GET: the Room has
      // no verified View yet, and an intermediate render would flash an
      // unconfirmed "Room unavailable" panel before the members arrive.
      state.pending='read';
      const room=await api.getRoom(roomId);
      if(token!==generation)return false;
      if(room.id.toLowerCase()!==roomId.toLowerCase())throw Error('服务端返回的房间 ID 不一致，请重新验证。');
      state.view=room;state.currentConfirmed=true;state.error='';state.stale=false;state.outcomeUnknown=false;
      state.errorCode='';state.errorStatus=0;
      revokedNotified=false;
      reconcileRoomSocket(room);
      return true;
    }catch(error){
      // An unknown write outcome must be reconciled through GET /rooms/current.
      if(token===generation)failure(error,roomId?'read':write);
      return false;
    }finally{if(token===generation){state.pending=null;emit();flushRoomChange();}}
  }
  async function createRoom(){return enter('create');}
  async function joinRoom(){
    if(state.pending||!state.currentConfirmed||state.outcomeUnknown||state.roomId)return false;
    const normalized=state.joinCode.trim().toUpperCase();
    if(!ROOM_CODE.test(normalized)){
      state.error='请输入有效的六位房间码。';emit();return false;
    }
    state.joinCode=normalized;
    return enter('join');
  }
  async function restore(){
    if(state.pending)return false;
    const token=++generation,accountId=getAccountId();
    queuedRoomChange=false;queuedCloseVerification=false;queuedReturnVerification=false;
    cancelRecovery();socket?.close();
    // Retain the old locator on failure, but never display an unverified view.
    state.roomId=state.roomId||stored();state.view=null;state.currentConfirmed=false;
    state.pending='current';state.error='';state.stale=false;emit();
    try{
      const room=await api.getCurrentRoom();
      if(token!==generation||accountId!==getAccountId())return false;
      if(room===null){
        save(null);state.roomId=null;state.view=null;
      }else{
        if(!accountId||!UUID.test(room.id)||!['Lobby','Playing'].includes(room.state)||
           !room.members.some(m=>m.account_id===accountId)||
           (room.state==='Playing'&&!UUID.test(room.game_session_id||'')))
          throw Error('服务器返回的当前房间身份或状态不一致。');
        state.roomId=room.id;state.view=room;save(room.id);
        reconcileRoomSocket(room);
      }
      state.currentConfirmed=true;state.outcomeUnknown=false;state.error='';
      state.errorCode='';state.errorStatus=0;
      revokedNotified=false;
      return true;
    }catch(error){
      if(token!==generation||accountId!==getAccountId())return false;
      state.error=error?.message||'无法确认当前房间，请重试。';
      state.errorCode=typeof error?.code==='string'?error.code:'';
      state.errorStatus=Number.isInteger(error?.status)?error.status:0;
      state.currentConfirmed=false;state.view=null;
      if(error?.status===403||error?.status===404){
        // Authoritative denial: no accessible Room remains, so drop the stale
        // locator and let the entrance offer Create/Join again.
        trace('room-access-revoked',state.roomId,{status:error.status});
        save(null);state.roomId=null;state.currentConfirmed=true;
      }
      if(error?.status===401)Promise.resolve().then(onUnauthorized).catch(()=>{});
      return false;
    }finally{
      if(token===generation&&accountId===getAccountId()){
        state.pending=null;emit();flushRoomChange();
      }
    }
  }
  async function refresh(){
    return !state.currentConfirmed||state.outcomeUnknown||!state.roomId?restore():readRoom(state.roomId);
  }
  function authorizedMember(){
    if(!state.roomId||!state.view||state.view.state!=='Lobby'||
       state.pending||!state.currentConfirmed||state.stale||state.outcomeUnknown)return null;
    const id=getAccountId();
    return id ? state.view.members.find(member=>member.account_id===id)||null : null;
  }
  function allowedMutation(action,targetAccountId){
    const me=authorizedMember();
    if(!me)return false;
    const hostAccountId=state.view.host_account_id;
    const isHost=hostAccountId===me.account_id;
    if(action==='ready')return !isHost;
    if(action==='leave')return true;
    if(action==='disband')return isHost;
    if(action==='kick')return isHost&&targetAccountId!==me.account_id&&
      targetAccountId!==hostAccountId&&
      state.view.members.some(member=>member.account_id===targetAccountId);
    if(action==='start')return isHost&&state.view.members.length>=2&&
      state.view.members.length<=4&&state.view.members.filter(member=>member.account_id!==hostAccountId)
        .every(member=>member.is_ready);
    return false;
  }
  async function mutate(action,payload) {
    const target=payload?.targetAccountId;
    if(!allowedMutation(action,target))return false;
    const id=state.roomId, token=generation;
    if(action==='leave'||action==='disband'){
      // User-initiated terminal operations stop recovery immediately, not
      // only after HTTP 204. Unknown outcomes still preserve the Room locator.
      cancelRecovery();
      socket?.close();
    }
    state.pending=action;
    state.quietRead=false;
    state.error='';
    emit({silent:true});
    try{
      if(action==='ready')await api.setReady(id,payload.ready);
      else if(action==='leave')await api.leaveRoom(id);
      else if(action==='kick')await api.kickMember(id,target);
      else if(action==='disband')await api.disbandRoom(id);
      else if(action==='start'){
        const started=await api.startGame(id);
        if(token===generation&&started.room_id.toLowerCase()===id.toLowerCase())onStarted(started);
      }
      if(token!==generation)return false;
      if(action==='leave'||action==='disband'){
        // Only a confirmed 204 clears the Room locator; Session stays intact.
        reset({silent:true,confirmedEmpty:true});
        return true;
      }
      state.pending='read';state.quietRead=true;emit({silent:true});
      try{
        const latest=await api.getRoom(id);
        if(token!==generation||queuedCloseVerification||queuedReturnVerification)return false;
        if(latest.id.toLowerCase()!==id.toLowerCase())throw Error('服务端返回的房间 ID 不一致，请刷新房间。');
        state.view=latest;state.currentConfirmed=true;
        reconcileRoomSocket(latest);
        state.stale=false;
        state.outcomeUnknown=false;
        state.error='';
        state.errorCode='';state.errorStatus=0;
        return true;
      }catch(error){
        if(token!==generation||queuedCloseVerification||queuedReturnVerification)return false;
        const revoked=failure(error,'read');
        // A confirmed write followed by an authoritative 403/404 means the
        // Room locator has been invalidated. No Room ID remains to refresh.
        // For transient GET failures retain the locator and offer read-only retry.
        // A revocation already surfaces through the acknowledgement dialog, so
        // it does not also leave an inline error behind.
        if(!revoked)state.error=action==='start'
          ? ((error?.status===403||error?.status===404)
            ? '开始游戏请求已返回 201，但当前房间已无法访问，请返回房间入口。'
            : '开始游戏请求已返回 201，游戏可能已成功开始，但暂时无法确认最新房间状态。请刷新房间核实，勿重复点击「开始游戏」。')
          : ((error?.status===403||error?.status===404)
            ? '操作已获服务器受理，但当前房间已无法访问，请返回房间入口。'
            : '操作可能已完成，但暂时无法确认最新房间状态，请刷新房间。');
        return false;
      }
    }catch(error){
      if(token===generation)failure(error,'mutation',action);
      return false;
    }finally{
      if(token===generation){state.pending=null;state.quietRead=false;emit({silent:true});flushRoomChange();}
    }
  }
  async function setReady(ready){
    const me=authorizedMember();
    if(!me||state.view.host_account_id===me.account_id||typeof ready!=='boolean'||ready===me.is_ready)return false;
    return mutate('ready',{ready});
  }
  async function leaveRoom(){return mutate('leave');}
  async function kickMember(targetAccountId){return mutate('kick',{targetAccountId});}
  async function disbandRoom(){return mutate('disband');}
  async function startGame(){return mutate('start');}
  return {state,reset,setJoinCode,createRoom,joinRoom,restore,refresh,setReady,leaveRoom,kickMember,disbandRoom,startGame,allowedMutation,pauseNotifications,resumeNotifications,verifyOnReturn};
}
