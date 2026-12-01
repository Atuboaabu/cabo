import { passwordsMatch, passwordConfirmationFeedback, resendSecondsRemaining, VERIFICATION_COOLDOWN_MS } from './registration.js';
import { createAuthApi } from './auth-api.js';
import { createRoomApi } from './room-api.js';
import { createRoomSocket } from './room-ws.js';
import { createRealRoomState } from './real-room-state.js';
import { createGameApi } from './game-api.js';
import { createGameSocket } from './game-ws.js';
import { createRealGameState } from './real-game-state.js';
import { realGameMarkup, timeText, abilityPickComplete } from './real-game-page.js';

const root=document.querySelector('#app');
let screen='auth',authMode='login',notice='';
let verificationCooldownUntil=0;
let verificationRequestPending=false;
// Real cookie-auth state: public Account only, never copied into frontend state.
let realAuthState='checking', realAccount=null, realAuthError='', realBusy=false;
let realRoomConfirmation=null, realRoomDialogReturnFocus=null;
let activeDialog=null;
// Ephemeral per-card UI state only; the value itself stays in the game state.
let drawnCardOpen=false, drawnCardKey=null;
let pickOpen=false, pickKey=null, placementOpen=false, placementKey=null;
const DIALOG_FOCUSABLE='button:not([disabled]),a[href],input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';
function dialogFocusables(node){return [...node.querySelectorAll(DIALOG_FOCUSABLE)];}
function restoreDialogFocus(target){
 if(target?.isConnected){target.focus({preventScroll:true});return;}
 const action=target?.dataset?.action;
 const match=action?[...root.querySelectorAll('[data-action]')].find(el=>el.dataset.action===action):null;
 if(match){match.focus({preventScroll:true});return;}
 const fallback=root.querySelector('main h1,main h2');
 if(fallback){fallback.setAttribute('tabindex','-1');fallback.focus({preventScroll:true});}
}
function activateDialog(node,onClose,returnTarget=document.activeElement){
 if(activeDialog?.node===node){activeDialog.onClose=onClose;return;}
 if(activeDialog)deactivateDialog({restore:false});
 node.setAttribute('tabindex','-1');
 activeDialog={node,onClose,returnTarget:returnTarget||document.activeElement};
 const target=node.querySelector('[data-modal-cancel]')||dialogFocusables(node)[0]||node;
 target.focus({preventScroll:true});
}
function deactivateDialog({restore=true}={}){
 if(!activeDialog)return;
 const {returnTarget}=activeDialog;
 activeDialog=null;
 if(restore)restoreDialogFocus(returnTarget);
}
function syncOpenDialog(){
 const node=root.querySelector('[data-real-room-dialog] .modal');
 if(!node||activeDialog?.node===node)return;
 activateDialog(node,()=>dismissRealRoomDialog(),realRoomDialogReturnFocus);
}
document.addEventListener('keydown',e=>{
 if(!activeDialog)return;
 if(!activeDialog.node.isConnected){activeDialog=null;return;}
 if(e.key==='Escape'){e.preventDefault();e.stopPropagation();activeDialog.onClose();return;}
 if(e.key!=='Tab')return;
 const items=dialogFocusables(activeDialog.node);
 if(!items.length){e.preventDefault();activeDialog.node.focus();return;}
 const first=items[0],last=items[items.length-1],current=document.activeElement;
 if(e.shiftKey){
  if(current===first||!activeDialog.node.contains(current)){e.preventDefault();last.focus();}
 }else if(current===last||!activeDialog.node.contains(current)){
  e.preventDefault();first.focus();
 }
},true);
root.addEventListener('click',e=>{
 if(activeDialog&&e.target===activeDialog.node.parentElement){
  e.preventDefault();activeDialog.onClose();
 }
},true);
function updateRealGameClock(state){
 if(screen!=='real-game'||realAuthState!=='authenticated')return;
 const node=root.querySelector('[data-real-game-timer]');
 const readyNode=root.querySelector('[data-real-game-ready-timer]');
 const abilityNode=root.querySelector('[data-real-game-ability-timer]');
 const phase=state.view?.phase;
 const seconds=phase==='RoundIntermission'?state.readyRemainingSeconds:
  phase==='InitialPeek'?state.remainingSeconds:
  phase==='PlayerTurn'||phase==='FinalTurns'?state.turnRemainingSeconds:null;
 if(node&&seconds!=null){
  const text='⏱ '+timeText(seconds);
  if(node.textContent!==text)node.textContent=text;
 }
 if(readyNode&&state.readyRemainingSeconds!=null){
  const text='⏱ '+timeText(state.readyRemainingSeconds);
  if(readyNode.textContent!==text)readyNode.textContent=text;
 }
 if(abilityNode&&state.abilityRemainingSeconds!=null){
  const text=timeText(state.abilityRemainingSeconds);
  if(abilityNode.textContent!==text)abilityNode.textContent=text;
 }
}
function drawnCardStateKey(s){
 const c=s.context;
 if(!c||c.decision_type!=='HandleMainCard'||s.command||s.outcomeUnknown)return null;
 const fromDraw=c.main_card?.source==='DrawPile';
 const value=fromDraw?s.currentActionValue:c.main_card?.value;
 return Number.isInteger(value)?(c.turn_id||'')+':'+c.main_card.source+':'+value:null;
}
// Auto-open once per obtained card; a dismissal sticks until the next card.
function syncDrawnCardUi(s){
 const key=drawnCardStateKey(s);
 if(key===null){drawnCardOpen=false;drawnCardKey=null;}
 else if(key!==drawnCardKey){drawnCardKey=key;drawnCardOpen=true;}
 return drawnCardOpen;
}
function syncGameDrawnDialog(){
 const node=root.querySelector('[data-real-game-drawn] .modal');
 if(!node||activeDialog?.node===node)return;
 activateDialog(node,()=>dismissDrawnCard(),root.querySelector('[data-action="realGameViewDrawn"]'));
}
function dismissDrawnCard({restore=true}={}){
 drawnCardOpen=false;
 const veil=root.querySelector('[data-real-game-drawn]');
 if(veil?.remove)veil.remove();else render();
 deactivateDialog({restore});
}
let revealOpen=false, revealKey=null;
// Auto-open once per ability reveal decision; a dismissal sticks until the next one.
function syncRevealUi(s){
 const key=revealStateKey(s);
 if(key===null){revealOpen=false;revealKey=null;}
 else if(key!==revealKey){revealKey=key;revealOpen=true;}
 return revealOpen;
}
function revealStateKey(s){
 const c=s.context;
 if(!c||c.decision_type!=='ObserveAbilityReveal'||s.terminal)return null;
 return (c.turn_id||'')+':'+(c.ability_reveal?.decision_token||'');
}
function syncGameRevealDialog(){
 const node=root.querySelector('[data-real-game-reveal] .modal');
 if(!node||activeDialog?.node===node)return;
 activateDialog(node,()=>dismissReveal(),root.querySelector('[data-action="realGameEndAbility"]'));
}
function dismissReveal({restore=true}={}){
 revealOpen=false;
 const veil=root.querySelector('[data-real-game-reveal]');
 if(veil?.remove)veil.remove();else render();
 deactivateDialog({restore});
}
// A completed ability target pick confirms through a dialog, so the table stays
// clickable while the player is still choosing.
function pickStateKey(s){
 const c=s.context;
 if(!c||c.decision_type!=='ChooseAbilityTarget'||s.terminal)return null;
 const a=c.ability_targets,sel=s.abilitySelection;
 if(!a||!abilityPickComplete(a,sel))return null;
 const pick=sel.type==='Peek'?'p'+sel.position:sel.type==='Spy'?'s'+sel.ownerAccountId+':'+sel.position
  :'w'+sel.ownPosition+'>'+sel.otherOwnerAccountId+':'+sel.otherPosition;
 return (c.turn_id||'')+':'+a.decision_token+':'+pick;
}
function syncPickUi(s){
 const key=pickStateKey(s);
 if(key===null){pickOpen=false;pickKey=null;}
 else if(key!==pickKey){pickKey=key;pickOpen=true;}
 return pickOpen;
}
function syncGamePickDialog(){
 const node=root.querySelector('[data-real-game-pick] .modal');
 if(!node||activeDialog?.node===node)return;
 activateDialog(node,()=>dismissPick(),root.querySelector('[data-action="realGameEndAbility"]'));
}
function dismissPick({restore=true}={}){
 pickOpen=false;pickKey=null;
 realGames.clearSelection();
 deactivateDialog({restore});
}
function placementStateKey(s){
 const c=s.context;
 if(!c||c.decision_type!=='HandleReplacePlacement'||s.terminal)return null;
 return (c.turn_id||'')+':'+(c.replace_placement?.decision_token||'');
}
function syncPlacementUi(s){
 const key=placementStateKey(s);
 if(key===null){placementOpen=false;placementKey=null;}
 else if(key!==placementKey){placementKey=key;placementOpen=true;}
 return placementOpen;
}
function syncGamePlacementDialog(){
 const node=root.querySelector('[data-real-game-placement] .modal');
 if(!node||activeDialog?.node===node)return;
 activateDialog(node,()=>dismissPlacement(),root.querySelector('[data-action="realGameViewPlacement"]'));
}
function dismissPlacement({restore=true}={}){
 placementOpen=false;
 const veil=root.querySelector('[data-real-game-placement]');
 if(veil?.remove)veil.remove();else render();
 deactivateDialog({restore});
}
// One-off game confirmations (Call CABO, ending initial peek early) use the same
// ivory dialog as every other decision, never the browser's native confirm().
let gameConfirm=null, gameConfirmReturnFocus=null;
function gameConfirmMarkup(){
 if(!gameConfirm)return '';
 return '<div class="veil" data-real-game-confirm><section class="modal confirm-modal" role="dialog" aria-modal="true" aria-labelledby="real-game-confirm-title" aria-describedby="real-game-confirm-message" tabindex="-1">'+
  '<h2 id="real-game-confirm-title">'+esc(gameConfirm.title)+'</h2>'+
  '<p class="modal-note" id="real-game-confirm-message">'+esc(gameConfirm.message)+'</p>'+
  '<div class="button-row"><button type="button" class="outline" data-action="realGameConfirmCancel" data-modal-cancel>取消</button>'+
  '<button type="button" class="'+(gameConfirm.danger?'danger':'primary')+'" data-action="realGameConfirmApprove">'+esc(gameConfirm.confirmLabel||'确认')+'</button></div>'+
  '</section></div>';
}
function openGameConfirm(confirmation,returnTarget){
 gameConfirm=confirmation;
 gameConfirmReturnFocus=returnTarget||document.activeElement;
 const shell=root.querySelector('.app-shell');
 if(shell?.insertAdjacentHTML){
  shell.insertAdjacentHTML('beforeend',gameConfirmMarkup());
  syncGameConfirmDialog();
 }else render();
}
function syncGameConfirmDialog(){
 const node=root.querySelector('[data-real-game-confirm] .modal');
 if(!node||activeDialog?.node===node)return;
 activateDialog(node,()=>dismissGameConfirm(),gameConfirmReturnFocus);
}
function dismissGameConfirm({restore=true}={}){
 gameConfirm=null;
 const veil=root.querySelector('[data-real-game-confirm]');
 if(veil?.remove)veil.remove();else render();
 deactivateDialog({restore});
 gameConfirmReturnFocus=null;
}
function approveGameConfirm(){
 const c=gameConfirm;
 if(!c)return;
 dismissGameConfirm({restore:false});
 c.onApprove();
}
async function copyRealRoomCode(button){
 const code=root.querySelector('.real-room-code')?.textContent?.trim()||'';
 if(!code)return;
 let copied=false,selected=false;
 try{
  if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(code);copied=true;}
 }catch{/* Permission denied: fall through to selecting the visible code. */}
 if(!copied){
  try{
   const node=root.querySelector('.real-room-code');
   const range=document.createRange();
   range.selectNodeContents(node);
   const selection=window.getSelection();
   selection.removeAllRanges();selection.addRange(range);
   selected=true;
  }catch{/* Selection is an optional manual-copy fallback. */}
 }
 const status=root.querySelector('[data-copy-status]');
 if(status){
  status.textContent=copied?'房间码已复制。':selected?'复制未获授权，已选中房间码，请手动复制。':'复制失败，请手动选择房间码。';
  status.dataset.tone=copied?'success':'error';
 }
 if(copied&&button.isConnected){
  const original=button.textContent;
  button.textContent='已复制';
  setTimeout(()=>{if(button.isConnected&&button.textContent==='已复制')button.textContent=original;},1800);
 }
}
let roomStorage=null;
try{roomStorage=window.sessionStorage;}catch{/* optional navigation storage */}
const realGames=createRealGameState({
 api:createGameApi(),storage:roomStorage,
 createSocket:options=>createGameSocket(options),
 getAccountId:()=>realAccount?.id,
 onChange:(state,options)=>{
  if(options?.tick){updateRealGameClock(state);return;}
  if(screen==='real-game'&&realAuthState==='authenticated')render();
 },
 onUnauthorized:()=>restoreRealSession({skipRoomRestore:true}),
 onAborted:()=>{void reconcileRoomAfterGame('aborted');},
 onForcedClose:()=>{void reconcileRoomAfterGame('closed');}
});
const enterRealGame=(id,roomId)=>{
 if(realAuthState!=='authenticated'||!id)return;
 if(screen==='real-game'&&realGames.state.gameId===id)return;
 notice='';screen='real-game';realRooms.pauseNotifications();
 drawnCardOpen=false;drawnCardKey=null;revealOpen=false;revealKey=null;
 pickOpen=false;pickKey=null;placementOpen=false;placementKey=null;
 void realGames.enter(id,roomId);render();
};
function discoveredGame(room){
 if(room?.state!=='Playing'||!room.members.some(m=>m.account_id===realAccount?.id))return null;
 return room.game_session_id||null;
}
const realRooms=createRealRoomState({
 api:createRoomApi(),storage:roomStorage,
 createSocket:options=>createRoomSocket(options),
 getAccountId:()=>realAccount?.id,
 onChange:(state,options)=>{
  if(realAuthState!=='authenticated'||screen!=='real-account')return;
  const id=discoveredGame(state.view);
  if(id&&!state.stale&&!state.pending){enterRealGame(id,state.view.id);return;}
  if(options?.silent&&renderSilentRoom())return;
  render();
 },
 onUnauthorized:()=>restoreRealSession({skipRoomRestore:true}),
 onStarted:started=>enterRealGame(started.id,started.room_id)
});
let roomAfterGameFlow=null;
function refreshCurrentRoomAfterGame(){
 // GET /rooms/current is the only authority after Kick/Disband; the old
 // Room locator may already be revoked.
 if(!roomAfterGameFlow)roomAfterGameFlow=realRooms.restore().finally(()=>{roomAfterGameFlow=null;});
 return roomAfterGameFlow;
}
// Aborted results and server-forced WS closes both require the same
// authoritative room check. If the account no longer belongs to a room, the
// only honest destinations are the account home and a revoked-membership
// notice; otherwise the result page stays visible with a return-room action.
async function reconcileRoomAfterGame(reason){
 if(realAuthState!=='authenticated'||screen!=='real-game'||!realAccount)return;
 const previousRoom=realRooms.state.view;
 const wasHost=previousRoom?.host_account_id===realAccount.id;
 await refreshCurrentRoomAfterGame();
 if(realAuthState!=='authenticated'||screen!=='real-game')return;
 if(!realRooms.state.currentConfirmed)return;
 if(!realRooms.state.view){
  screen='real-account';
  realGames.reset({keepLocator:true});
  const prefix=reason==='aborted'?'对局已被房主中止。':'';
  notice=prefix+(wasHost?'房间已解散。':'你已被移出房间或房间已解散。');
  render();
  return;
 }
 if(reason==='aborted'){
  notice='对局已被房主中止，房间已回到大厅，可返回房间。';
  render();
 }
}
async function returnToRoomAfterGame(){
 if(realAuthState!=='authenticated')return;
 const previousRoom=realRooms.state.view;
 const wasHost=previousRoom?.host_account_id===realAccount?.id;
 const aborted=realGames.state.result?.state==='Aborted';
 screen='real-account';
 realGames.reset({keepLocator:true});
 notice=aborted?'对局已被房主中止。':'';
 render();
 await refreshCurrentRoomAfterGame();
 if(realAuthState!=='authenticated'||screen!=='real-account')return;
 if(realRooms.state.currentConfirmed&&!realRooms.state.view){
  notice=(aborted?'对局已被房主中止。':'')+(wasHost?'房间已解散。':'你已被移出房间或房间已解散。');
  render();
 }else if(aborted&&realRooms.state.currentConfirmed&&realRooms.state.view){
  notice='对局已被房主中止，已回到房间大厅。';
  render();
 }
}
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const roomStateLabel=state=>({Lobby:'等待开始',Playing:'游戏进行中'}[state]||state);
const btn=(label,action,kind='outline',disabled=false)=>'<button type="button" class="'+kind+'" data-action="'+esc(action)+'" '+(disabled?'disabled':'')+'>'+esc(label)+'</button>';
// Shared blocking/empty state: one clear status, one explanation, visible exits.
// body is trusted markup built in this module, never server text.
function statePanel({tone='info',eyebrow='',title,error='',body='',actions='',busy=false}){
 return '<article class="paper-card state-panel'+(tone==='error'?' state-panel-error':'')+'"'+(busy?' aria-busy="true"':'')+'>'+
  '<span class="state-ornament" aria-hidden="true">'+(tone==='error'?'♧':'♤')+'</span>'+
  '<div class="state-copy"><span class="eyebrow">'+esc(eyebrow)+'</span><h2>'+esc(title)+'</h2>'+
  (error?'<p class="form-feedback state-error" role="alert">'+esc(error)+'</p>':'')+body+'</div>'+
  (actions?'<div class="state-actions">'+actions+'</div>':'')+'</article>';
}
function realRoomDialogMarkup(){
 if(!realRoomConfirmation)return '';
 return '<div class="veil" data-real-room-dialog><section class="modal" role="dialog" aria-modal="true" aria-labelledby="real-room-modal-title" aria-describedby="real-room-modal-message" tabindex="-1"><h2 id="real-room-modal-title">'+esc(realRoomConfirmation.title)+'</h2><p id="real-room-modal-message">'+esc(realRoomConfirmation.message)+'</p><div class="button-row"><button type="button" class="outline" data-action="realRoomCancel" data-modal-cancel>取消</button><button type="button" class="'+(realRoomConfirmation.danger?'danger':'primary')+'" data-action="realRoomApprove">确认</button></div></section></div>';
}
function showRealRoomDialog(returnTarget){
 realRoomDialogReturnFocus=returnTarget||document.activeElement;
 const shell=root.querySelector('.app-shell');
 if(shell?.insertAdjacentHTML){
  shell.insertAdjacentHTML('beforeend',realRoomDialogMarkup());
  syncOpenDialog();
 }else render();
}
function dismissRealRoomDialog({restore=true}={}){
 realRoomConfirmation=null;
 const modalNode=root.querySelector('[data-real-room-dialog]');
 if(modalNode?.remove)modalNode.remove();
 else if(screen==='real-account')render();
 deactivateDialog({restore});
 realRoomDialogReturnFocus=null;
}
function topAccountMarkup(){
 if(realAuthState!=='authenticated'||!realAccount)return '';
 return '<div class="top-account" aria-label="当前登录账号">'+
  '<span class="top-account-avatar" aria-hidden="true">'+esc(realAccount.username[0]||'?')+'</span>'+
  '<span class="top-account-copy"><strong>'+esc(realAccount.username)+'</strong><small>'+esc(realAccount.email)+'</small></span>'+
  '<button type="button" class="outline small top-logout" data-action="realLogout" '+(realBusy?'disabled':'')+'>退出登录</button></div>';
}
function shell(inner,cls=''){
 const mode=screen==='real-account'?'账号大厅':screen==='real-game'?'对局':
  realAuthState==='checking'?'正在认证':realAuthState==='unavailable'?'认证不可用':
  authMode==='registered'?'账号注册':authMode==='register'?'账号注册':'账号登录';
 return '<div class="app-shell"><header class="topbar"><div class="brand"><span class="brand-icon">♤</span>cabo</div><div class="top-actions">'+(topAccountMarkup()||'<span class="mode-tag">'+mode+'</span>')+'</div></header>'+
  (notice?'<div class="notice '+(notice.startsWith('✕')?'error':notice.startsWith('✓')?'success':'')+'" role="'+(notice.startsWith('✕')?'alert':'status')+'">'+esc(notice)+btn('×','dismiss','close')+'</div>':'')+
  '<main class="main '+cls+'">'+inner+'</main><footer class="footer">一张圆桌，一起 CABO。</footer>'+
  (screen==='real-account'?realRoomDialogMarkup():screen==='real-game'?gameConfirmMarkup():'')+'</div>';
}
const seatLayouts={
 1:[[50,84]],
 2:[[50,84],[50,18]],
 3:[[50,84],[16,30],[84,30]],
 4:[[50,84],[15,46],[50,18],[85,46]]
};
function roomSeatsMarkup(r,members,lobby,isHost,locked){
 const viewer=Math.max(0,members.findIndex(member=>member.account_id===realAccount.id));
 const layout=seatLayouts[Math.min(4,Math.max(1,members.length))];
 return members.map((member,index)=>{
  const pos=layout[(index-viewer+members.length)%members.length];
  const self=member.account_id===realAccount.id;
  const roomHost=member.account_id===r.host_account_id;
  const kick=lobby&&isHost&&!self&&!roomHost
   ? '<button type="button" class="small outline seat-kick" data-action="realRoomKick:'+esc(member.account_id)+'" '+(locked?'disabled':'')+'>踢出</button>'
   : '';
  const ready=roomHost?'':'<span class="seat-chip '+(member.is_ready?'ready':'unready')+'">'+(member.is_ready?'✓ 已准备':'○ 未准备')+'</span>';
  const caption=ready||kick?'<div class="seat-caption">'+ready+kick+'</div>':'';
  return '<div class="member seat'+(self?' is-you':'')+'" data-room-member="'+esc(member.account_id)+'" style="--seat-x:'+pos[0]+'%;--seat-y:'+pos[1]+'%">'+
   '<div class="seat-name"><span class="player-bubble seat-avatar" aria-hidden="true">'+(self?'你':esc(member.username[0]||'?'))+'</span><strong>'+esc(member.username)+'</strong>'+(roomHost?'<span class="gold-chip">房主</span>':'')+'</div>'+
   caption+
  '</div>';
 }).join('');
}
function realRoomPanel(){
 const room=realRooms.state,waiting=!!room.pending;
 if(!room.currentConfirmed){
  const network=!room.errorStatus||room.errorStatus>=500;
  const title=waiting?'正在确认当前房间':room.outcomeUnknown?'操作结果尚不能确认':'无法确认当前房间';
  const details=waiting
   ? '<p role="status" aria-live="polite">正在向服务器查询当前账号所在房间…</p><p class="hint">确认成功前暂不可创建或加入房间。</p>'
   : room.outcomeUnknown
    ? '<p>上次请求可能已在服务器完成，请先重新查询当前账号所在房间，再继续创建或加入。</p><p class="hint">退出登录不会解除房间成员身份。</p>'
    : network
     ? '<p>暂时无法连接房间服务。网络错误不代表房间已解散，可以重新查询。</p><p class="hint">确认成功前暂不可创建或加入房间。</p>'
     : '<p>服务器尚未确认你的房间访问资格。</p><p class="hint">确认成功前暂不可创建或加入房间；可以重新查询或退出登录。</p>';
  return '<section class="real-room-area">'+statePanel({
   tone:room.error?'error':'info',eyebrow:'ROOM STATUS',title,error:room.error,body:details,busy:waiting,
   actions:btn('重新查询当前房间','realRoomRecheck','primary',waiting||realBusy)
  })+'</section>';
 }
 const error=room.error?'<p class="real-room-feedback" data-tone="error" role="alert">'+esc(room.error)+'</p>':'';
 const showPending=waiting&&!['ready','kick','leave','disband','start'].includes(room.pending)&&!(room.pending==='read'&&room.quietRead);
 const pending=showPending?'<p class="real-room-feedback" data-tone="info" role="status">正在'+({create:'创建房间',join:'加入房间',read:'同步服务器房间信息'}[room.pending]||'处理房间请求')+'…</p>':'';
 if(room.roomId){
  const r=room.view,members=r?[...r.members].sort((a,b)=>a.seat_index-b.seat_index):[];
  const knownGame=discoveredGame(r);
  const me=r?.members.find(m=>m.account_id===realAccount.id);
  const isHost=!!r&&r.host_account_id===realAccount.id;
  const lobby=r?.state==='Lobby'&&!!me;
  const locked=waiting||room.stale||room.outcomeUnknown||realBusy;
  const startReason=!lobby||!isHost?null
   :waiting?'正在同步房间状态，完成后可以开始游戏。'
   :room.outcomeUnknown?'上次操作结果尚未确认，请先重新查询房间。'
   :room.stale?'房间信息尚未确认，请刷新房间后再开始。'
   :realBusy?'正在处理其他请求，完成后可以开始游戏。'
   :members.length<2?'至少需要 2 名玩家才能开始游戏。'
   :members.some(member=>member.account_id!==r.host_account_id&&!member.is_ready)?'所有其他玩家准备后才能开始游戏。'
   :null;
  const startReasonMarkup=lobby&&isHost&&startReason?'<p class="hint real-start-reason" id="real-start-reason" role="status">'+esc(startReason)+'</p>':'';
  const lobbyActions=lobby?'<div class="real-lobby-actions table-dock-actions">'
   +(!isHost?'<button type="button" class="primary dock-wide" data-action="realRoomReady" '+(locked?'disabled':'')+'>'+(me.is_ready?'取消准备':'准备')+'</button>':'')
   +(isHost?'<button type="button" class="primary table-start" data-action="realRoomStart" '+(lobby&&!locked&&realRooms.allowedMutation('start')?'':'disabled'+(startReason?' aria-describedby="real-start-reason"':''))+'>开始游戏</button>':'')
   +'<button type="button" class="outline'+(!isHost?' dock-wide':'')+'" data-action="realRoomLeave" '+(locked?'disabled':'')+'>离开房间</button>'
   +(isHost?'<button type="button" class="danger" data-action="realRoomDisband" '+(locked?'disabled':'')+'>解散房间</button>':'')
   +'</div>':'';
  const playingMarkup=r?.state==='Playing'
   ? '<p class="real-room-feedback table-play-state" role="status" data-tone="info"><strong>游戏已开始。</strong> '+(knownGame?'游戏信息已同步，可进入游戏。':'游戏信息尚未同步，请刷新房间。')+'</p>'+(knownGame?'<button type="button" class="primary table-enter" data-action="realGameResume" '+(room.stale||waiting||room.outcomeUnknown?'disabled':'')+'>进入真实游戏</button>':'')
   : '';
  const seats=r?roomSeatsMarkup(r,members,lobby,isHost,locked):'';
  const hostName=members.find(member=>member.account_id===r?.host_account_id)?.username||'—';
  const roomMeta=r?'<div class="room-meta" role="group" aria-label="房间信息">'
   +'<span class="room-meta-code"><small>房间码</small><strong class="real-room-code">'+esc(r.room_code)+'</strong><button type="button" class="outline small real-room-copy" data-action="realRoomCopy" aria-label="复制房间码" '+(waiting?'disabled':'')+'>复制</button><span class="copy-feedback" data-copy-status role="status" aria-live="polite"></span></span>'
   +'<span class="room-meta-item"><small>状态</small><strong>'+esc(roomStateLabel(r.state))+'</strong></span>'
   +'<span class="room-meta-item"><small>人数</small><strong>'+members.length+' / 4</strong></span>'
   +'<span class="room-meta-item room-meta-host"><strong>房主：'+esc(hostName)+'</strong></span>'
   +'</div>':'';
  const tableDock=lobbyActions||playingMarkup||room.stale
   ?'<div class="table-dock">'
    +(room.stale?'<p class="real-room-feedback" data-tone="info" role="status">这是上次确认的房间信息，请刷新后核实最新状态。</p>':'')
    +playingMarkup+lobbyActions+startReasonMarkup+
   '</div>'
   :'';
  return '<section class="real-room-area"><div class="section-heading"><div><span class="eyebrow">牌桌</span><h2>当前房间</h2><p class="hint">2–4 人围桌，新成员自动落座。</p></div><button type="button" class="outline" data-action="realRoomRefresh" '+(waiting?'disabled':'')+'>刷新房间</button></div>'
   +pending+error+roomMeta+(r?'<article class="real-room-card room-table-card"><div class="room-table" data-room-count="'+members.length+'">'+
    '<div class="room-table-felt" aria-hidden="true"><span class="felt-pip pip-a">♤</span><span class="felt-pip pip-b">♧</span><span class="felt-line"></span></div>'+
    '<h3 class="sr-only">成员与座位</h3><div class="member-list seat-ring">'+seats+'</div>'+
    tableDock+'</div></article>'
   :statePanel({tone:'error',eyebrow:'ROOM ACCESS',title:'房间信息暂不可用',error:room.error,
     body:'<p>服务器尚未确认房间访问权限，目前不展示成员。</p><p class="hint">如查询失败，请点击「刷新房间」。网络错误并不代表房间已解散。</p>',
     actions:btn('刷新房间','realRoomRefresh','primary',waiting||realBusy)}))+'</section>';
 }
 return '<section class="real-room-area"><div class="section-heading"><div><span class="eyebrow">牌桌</span><h2>房间大厅</h2><p class="hint">加入朋友的牌桌，或自己开一桌。</p></div></div>'+pending+error
 +'<div class="paper-card lobby-entry">'
 +'<div class="lobby-zone lobby-join"><span class="lobby-suit" aria-hidden="true">♧</span><h3>有桌号？直接入座</h3><p>输入朋友给你的六位房间码。</p><form id="real-room-join-form" class="lobby-join-form"><label for="real-room-code">六位房间码</label><input id="real-room-code" class="lobby-code-input" name="roomCode" maxlength="6" minlength="6" required autocomplete="off" spellcheck="false" autocapitalize="characters" placeholder="ABC234" value="'+esc(room.joinCode)+'" '+(waiting?'disabled':'')+'><button type="submit" class="gold full" '+(waiting?'disabled':'')+'>加入房间</button></form></div>'
 +'<div class="lobby-divider" aria-hidden="true"><span>或</span></div>'
 +'<div class="lobby-zone lobby-create"><span class="lobby-suit" aria-hidden="true">♤</span><h3>开一桌</h3><p>成为房主，邀请 1–3 位朋友，2–4 人即可开局。</p><button type="button" class="outline full" data-action="realRoomCreate" '+(waiting?'disabled':'')+'>创建房间</button></div>'
 +'</div></section>';
}
// WebSocket notifications update only the real Room area, leaving the
// account header, dialogs, scroll position and other controls untouched.
// Reconcile the existing Room DOM rather than replacing the whole Room/card.
// In particular Ready/Unready only changes the member's badge and action text.
function syncRoomNode(current,next){
 if(current.nodeType!==next.nodeType||
    (current.nodeType===1&&current.tagName!==next.tagName)){
  current.replaceWith(next.cloneNode(true));return;
 }
 if(current.nodeType===3){
  if(current.nodeValue!==next.nodeValue)current.nodeValue=next.nodeValue;
  return;
 }
 if(current.nodeType!==1)return;
 for(const attribute of [...current.attributes]){
  if(!next.hasAttribute(attribute.name))current.removeAttribute(attribute.name);
 }
 for(const attribute of [...next.attributes]){
  if(current.getAttribute(attribute.name)!==attribute.value)
   current.setAttribute(attribute.name,attribute.value);
 }
 if(current.classList.contains('member-list')){
  const known=new Map([...current.children].map(node=>[node.getAttribute('data-room-member'),node]));
  const wanted=new Set();
  for(let i=0;i<next.children.length;i++){
   const candidate=next.children[i],id=candidate.getAttribute('data-room-member');
   wanted.add(id);
   const existing=known.get(id);
   if(!existing){
    current.insertBefore(candidate.cloneNode(true),current.children[i]||null);
   }else{
    if(current.children[i]!==existing)current.insertBefore(existing,current.children[i]||null);
    syncRoomNode(existing,candidate);
   }
  }
  for(const child of [...current.children]){
   if(!wanted.has(child.getAttribute('data-room-member')))child.remove();
  }
  return;
 }
 // Preserve stable cards/buttons and change text/attributes only when needed.
 let i=0;
 while(i<next.childNodes.length){
  const incoming=next.childNodes[i],existing=current.childNodes[i];
  if(!existing)current.appendChild(incoming.cloneNode(true));
  else syncRoomNode(existing,incoming);
  i++;
 }
 while(current.childNodes.length>next.childNodes.length)current.lastChild.remove();
}
function renderSilentRoom(){
 const section=root.querySelector('.real-room-area');
 if(!section)return false;
 if(typeof document.createElement!=='function'){
  section.outerHTML=realRoomPanel();return true;
 }
 const template=document.createElement('template');
 template.innerHTML=realRoomPanel();
 syncRoomNode(section,template.content.firstElementChild);
 return true;
}
function realAccountPage(){
 return shell('<section class="dashboard real-account-page"><div class="account-hero"><div class="intro"><span class="eyebrow">账号与房间</span><h1>欢迎回来，'+esc(realAccount.username)+'</h1><p>创建或加入房间，和朋友开始一局 CABO。</p></div><span class="account-ornament" aria-hidden="true">♤</span></div>'+
  '<p id="real-auth-feedback" class="hint form-feedback account-feedback" '+(realAuthError?'data-tone="error" role="alert"':'role="status"')+' aria-live="polite">'+esc(realAuthError)+'</p>'+
  realRoomPanel()+'</section>','dashboard-main');
}
function realAuthLoading(){
 return shell('<section class="auth-stage"><div class="auth-panel" aria-busy="true"><div class="ornament" aria-hidden="true">♤　♧　♤</div><h2>正在检查登录状态…</h2><p class="subtitle" role="status">正在通过服务器恢复会话。</p><p class="hint">此操作只读取账号状态，不会修改任何房间或对局数据。</p></div></section>','auth-main');
}
function realAuthUnavailable(){
 return shell('<section class="auth-stage"><div class="auth-panel"><div class="ornament" aria-hidden="true">♤　♧　♤</div><h2>认证服务暂不可用</h2><p class="form-feedback" data-tone="error" role="alert">'+esc(realAuthError||'无法确认当前登录状态，请稍后重试。')+'</p><button type="button" class="primary full" data-action="retryRealAuth">重试连接</button><p class="hint">当前状态未知，并不代表已退出登录；请确认后端服务与网络后重试。</p></div></section>','auth-main');
}
function authentication(){
 if(authMode==='registered')return shell('<section class="auth-stage"><div class="felt-table" aria-hidden="true"><div class="table-line"></div></div><div class="auth-panel"><div class="ornament">♧　♤　♧</div><h1 class="auth-logo">cabo</h1><div class="rule"></div><h2>注册成功</h2><p class="registration-complete" role="status">账号已创建，请返回登录页面使用邮箱和密码登录。</p><button type="button" class="primary full" data-auth="login">返回登录</button></div></section>','auth-main');
 const registration=authMode==='register';
 const [heading,subtitle,submit]=registration
  ?['加入 CABO 圆桌','设置账号，和朋友一起开局。','验证并注册']
  :['入座，开始这一局','欢迎回到 CABO。','登录'];
 const email='<label>邮箱<input type="email" name="email" required autocomplete="email" placeholder="输入可接收邮件的邮箱地址"></label>';
 const password='<label>密码<input type="password" name="password" required autocomplete="'+(registration?'new-password':'current-password')+'" placeholder="输入密码"></label>';
 const confirmation=registration?'<label>确认密码<input type="password" name="confirmPassword" required autocomplete="new-password" placeholder="再次输入密码" aria-describedby="password-confirmation-status"></label><p class="hint password-confirmation-status" id="password-confirmation-status" role="status" aria-live="polite"></p>':'';
 const seconds=resendSecondsRemaining(verificationCooldownUntil);
 const code=registration?'<div class="registration-verification"><label for="registration-code">验证码</label><div class="code-row"><input id="registration-code" name="code" inputmode="numeric" pattern="[0-9]+" autocomplete="one-time-code" required placeholder="输入验证码" aria-describedby="registration-code-status"><button type="button" class="outline" data-action="requestRegistrationCode" '+(seconds>0||verificationRequestPending?'disabled':'')+'>'+(seconds>0?seconds+'秒后重发':verificationRequestPending?'发送中…':'发送验证码')+'</button></div><p class="hint form-feedback" id="registration-code-status" role="status" aria-live="polite"></p></div>':'';
 const nickname=registration?'<label>昵称<input type="text" name="nickname" required autocomplete="nickname" placeholder="设置昵称（不可重复）"></label>':'';
 const authLinks=registration?[['login','返回登录']]:[['register','注册账号']];
 return shell('<section class="auth-stage"><div class="felt-table" aria-hidden="true"><div class="table-line"></div><div class="ornamental-deck">♠<small>CABO</small></div></div><div class="auth-panel"><div class="ornament">♧　♤　♧</div><h1 class="auth-logo">cabo</h1><div class="rule"></div><h2>'+heading+'</h2><p class="subtitle">'+subtitle+'</p><form id="auth-form">'+email+nickname+password+confirmation+code+'<button class="primary full" type="submit">'+submit+'</button>'+(registration?'<p class="hint form-feedback" id="registration-feedback" role="status" aria-live="polite"></p>':'<p class="hint form-feedback" id="login-feedback" role="status" aria-live="polite"></p>')+'</form><div class="auth-bottom">'+authLinks.map(([mode,label])=>'<a href="#'+mode+'" data-auth="'+mode+'">'+label+'</a>').join(' · ')+'</div></div></section>','auth-main');
}
function render(){
 if(screen!=='real-game')gameConfirm=null;
 if(screen==='real-game'&&realAuthState==='authenticated'){
  const showDrawnCard=syncDrawnCardUi(realGames.state);
  const showReveal=syncRevealUi(realGames.state);
  const showPick=syncPickUi(realGames.state);
  const showPlacement=syncPlacementUi(realGames.state);
  root.innerHTML=shell(realGameMarkup(realGames.state,{showDrawnCard,showReveal,showPick,showPlacement}),'game-main');
  syncGameDrawnDialog();syncGameRevealDialog();syncGamePickDialog();syncGamePlacementDialog();syncGameConfirmDialog();return;
 }
 if(realAuthState==='checking'){root.innerHTML=realAuthLoading();return;}
 if(realAuthState==='unavailable'){root.innerHTML=realAuthUnavailable();return;}
 if(realAuthState==='authenticated'&&screen==='auth')screen='real-account';
 if(screen==='real-account'&&realAuthState!=='authenticated')screen='auth';
 if(screen==='real-account'){
  if(!realBusy)realRooms.resumeNotifications();
  root.innerHTML=realAccountPage();syncOpenDialog();return;
 }
 screen='auth';
 root.innerHTML=authentication();
}
// HttpOnly Cookie remains browser-managed; only public Account fields live here.
async function restoreRealSession({skipRoomRestore=false}={}){
 realAuthState='checking';realRoomConfirmation=null;
 realRooms.pauseNotifications();realGames.reset({keepLocator:true});realRooms.reset({keepLocator:true});render();
 try{
  const account=await createAuthApi().getMe();
  if(realAccount?.id && realAccount.id!==account.id){realGames.reset();realRoomConfirmation=null;
   realRooms.reset(); // Account switch must not reuse a previous member's Room View.
  }
  realAccount=account;realAuthState='authenticated';realAuthError='';screen='real-account';
  if(!skipRoomRestore)await realRooms.restore();
   if(!skipRoomRestore&&realRooms.state.currentConfirmed&&screen!=='real-game')realGames.reset();
 }catch(error){
  realAccount=null;screen='auth';authMode='login';
  if(error.status===401){
   realAuthState='anonymous';realAuthError='';realRoomConfirmation=null;realRooms.reset();realGames.reset();
  }else{
   realAuthState='unavailable';
   realAuthError=error.message||'认证服务暂不可用，无法确认当前会话。';
  }
 }
 render();
}
async function submitRealLogin(form,data){
 if(realBusy)return;
 const button=form.querySelector('button[type="submit"]');
 const feedback=form.querySelector('#login-feedback');
 realBusy=true;
 if(button)button.disabled=true;
 showFormFeedback(feedback,'正在登录…','info');
 try{
  const account=await createAuthApi().login({email:data.email,password:data.password});
  if(realAccount?.id && realAccount.id!==account.id){realGames.reset();realRoomConfirmation=null;realRooms.reset();}
  realRooms.pauseNotifications();realRooms.reset({keepLocator:true});realGames.reset({keepLocator:true});
  realAccount=account;
  realAuthState='authenticated';
  realAuthError='';
  screen='real-account';
  notice='';
  await realRooms.restore();
  if(realRooms.state.currentConfirmed&&screen!=='real-game')realGames.reset();
  render();
 }catch(error){
  if(form.isConnected)showFormFeedback(feedback,error.message||'登录失败，请稍后再试。','error');
 }finally{
  realBusy=false;
  if(button?.isConnected)button.disabled=false;
  else if(screen==='real-account')render();
 }
}
async function logoutRealSession(){
 if(realBusy||realAuthState!=='authenticated')return;
 realBusy=true;realAuthError='';realRoomConfirmation=null;
 realRooms.pauseNotifications();realGames.reset({keepLocator:true});realRooms.reset({keepLocator:true});render();
 try{
  await createAuthApi().logout();
  realGames.reset();realRoomConfirmation=null;
  realRooms.reset();
  realAccount=null;realAuthState='anonymous';screen='auth';authMode='login';
 }catch(error){
  if(error.status===401){
   realGames.reset();realRoomConfirmation=null;
   realRooms.reset();
   realAccount=null;realAuthState='anonymous';screen='auth';authMode='login';
  }else{
   // A network failure is not evidence that the server revoked the session.
   await restoreRealSession();
   realAuthError=error.message||'无法确认退出结果，请重试。';
  }
 }finally{realBusy=false;render();}
}
// Registration uses the real Auth API. Form values remain in the DOM on errors
// for correction. Keep feedback close to the relevant field, with a clear
// visual state.
function showFormFeedback(element, message, tone='info'){
 if(!element)return;
 element.textContent=message;
 if(message)element.dataset.tone=tone;
 else delete element.dataset.tone;
 element.setAttribute('role',tone==='error'?'alert':'status');
}
function updateVerificationCountdown(){
 const seconds=resendSecondsRemaining(verificationCooldownUntil);
 const button=root.querySelector('#auth-form [data-action="requestRegistrationCode"]');
 if(!button)return;
 button.disabled=verificationRequestPending||seconds>0;
 button.textContent=seconds>0?seconds+'秒后重发':verificationRequestPending?'发送中…':'发送验证码';
}
function updatePasswordConfirmation(form){
 const password=form?.elements.namedItem('password');
 const confirmation=form?.elements.namedItem('confirmPassword');
 const message=form?.querySelector('#password-confirmation-status');
 if(!password||!confirmation||!message)return;
 const error=passwordConfirmationFeedback(password.value,confirmation.value);
 confirmation.setCustomValidity(error);
 confirmation.setAttribute('aria-invalid',error?'true':'false');
 showFormFeedback(message,error,error?'error':'info');
}
async function requestRealRegistrationCode(button){
 if(verificationRequestPending||resendSecondsRemaining(verificationCooldownUntil)>0)return;
 const form=root.querySelector('#auth-form');
 const email=form?.elements.namedItem('email');
 if(!email||!email.reportValidity()||button.disabled)return;
 const status=form.querySelector('#registration-code-status');
 verificationRequestPending=true;
 updateVerificationCountdown();
 showFormFeedback(status,'正在发送验证码…','info');
 try{
  const api=createAuthApi();
  await api.requestRegistrationCode(email.value);
  verificationCooldownUntil=Date.now()+VERIFICATION_COOLDOWN_MS;
  if(form.isConnected)showFormFeedback(status,'验证码请求已受理，请检查邮箱。','success');
 }catch(error){
  if(form.isConnected)showFormFeedback(status,error.message||'验证码发送失败，请稍后重试。','error');
 }finally{
  verificationRequestPending=false;
  updateVerificationCountdown();
 }
}
async function submitRealRegistration(form,data){
 const button=form.querySelector('button[type="submit"]');
 const codeButton=form.querySelector('[data-action="requestRegistrationCode"]');
 const feedback=form.querySelector('#registration-feedback');
 if(!button||button.disabled)return;
 button.disabled=true;
 if(codeButton)codeButton.disabled=true;
 showFormFeedback(feedback,'正在提交注册…','info');
 try{
  const api=createAuthApi();
  await api.register({nickname:data.nickname,email:data.email,password:data.password,code:data.code});
  if(form.isConnected && authMode==='register'){
   authMode='registered';notice='';render();
  }
 }catch(error){
  if(form.isConnected)showFormFeedback(feedback,error.message||'注册未完成，请稍后重试。','error');
 }finally{
  if(button.isConnected)button.disabled=false;
  if(codeButton?.isConnected)updateVerificationCountdown();
 }
}
function confirmRealRoom(action,targetAccountId,returnTarget){
 const r=realRooms.state;
 if(!r.view||r.pending||r.stale||r.outcomeUnknown||realBusy||r.view.state!=='Lobby'||!realAccount)return;
 if(!realRooms.allowedMutation(action,targetAccountId))return;
 const me=r.view.members.find(m=>m.account_id===realAccount.id);
 if(!me)return;
 const isHost=r.view.host_account_id===realAccount.id;
 let title,message,danger=false;
 if(action==='leave'){
  title='离开房间';
  if(isHost){
   message=r.view.members.length>1
    ? '你是房主，离开后房主将移交给最早加入的其他成员，房间保留。确定继续吗？'
    : '你是房主，也是房间内唯一成员，离开后房间将关闭。确定继续吗？';
   danger=r.view.members.length<=1;
  }else message='确定离开当前房间吗？';
 }else if(action==='disband'){
  title='解散房间';
  message='解散后房间将关闭，所有成员退出，无法恢复。确定解散吗？';
  danger=true;
 }else if(action==='kick'){
  const target=r.view.members.find(m=>m.account_id===targetAccountId);
  if(!target||target.account_id===r.view.host_account_id||target.account_id===me.account_id)return;
  title='踢出成员';
  message='确定将「'+target.username+'」踢出当前房间吗？';
  danger=true;
 }else return;
 realRoomConfirmation={action,targetAccountId,roomId:r.roomId,title,message,danger};
 showRealRoomDialog(returnTarget);
}
function approveRealRoom(){
 const c=realRoomConfirmation;
 dismissRealRoomDialog({restore:false});
 if(!c||c.roomId!==realRooms.state.roomId||realAuthState!=='authenticated'||
    screen!=='real-account'||realBusy||!realRooms.allowedMutation(c.action,c.targetAccountId))return;
 if(c.action==='leave')realRooms.leaveRoom();
 if(c.action==='kick')realRooms.kickMember(c.targetAccountId);
 if(c.action==='disband')realRooms.disbandRoom();
}
root.addEventListener('click',e=>{
 const link=e.target.closest('[data-auth]');
 if(link&&['login','register'].includes(link.dataset.auth)){
  e.preventDefault();authMode=link.dataset.auth;notice='';render();return;
 }
 const el=e.target.closest('[data-action]');if(!el||el.disabled)return;
 const a=el.dataset.action;
 if(a==='requestRegistrationCode'){requestRealRegistrationCode(el);return;}
 if(a==='realGameRefresh'){void realGames.sync();return;}
  if(a==='realGameRetry'){void realGames.retry();return;}
  if(a==='realGameEnd'){
   const s=realGames.state;
   const me=s.view?.players.find(p=>p.account_id===s.view.viewer_account_id);
   const remaining=me?2-me.initial_peek_confirmed_positions.length:0;
   if(me&&remaining>0){
    openGameConfirm({
     title:'结束初始查看',
     message:'还有 '+remaining+' 次查看机会，结束后将作废。确认结束？',
     confirmLabel:'结束查看',
     onApprove:()=>{void realGames.complete();}
    },el);
    return;
   }
   void realGames.complete();return;
  }
  if(a==='realGameBack'){
   if(realGames.state.terminal){void returnToRoomAfterGame();return;}
   realGames.reset({keepLocator:true});screen='real-account';render();return;
  }
 if(a==='realGameBackToRoom'){void returnToRoomAfterGame();return;}
  if(a==='realGameResume'){const r=realRooms.state.view;if(realRooms.state.currentConfirmed&&!realRooms.state.pending&&!realRooms.state.stale)enterRealGame(discoveredGame(r),r?.id);return;}
  if(a.startsWith('realPeek:')){void realGames.peek(Number(a.slice('realPeek:'.length)));return;}
  if(a==='realGameDraw'){void realGames.draw();return;}
  if(a==='realGameTakeDiscard'){void realGames.takeDiscard();return;}
  if(a==='realGameDiscardDrawn'){void realGames.discardDrawn();return;}
  if(a==='realGameReplaceSelected'){void realGames.replaceSelected();return;}
  if(a==='realGameClearSelection'){realGames.clearSelection();return;}
  if(a==='realGameViewDrawn'){drawnCardOpen=true;render();return;}
  if(a==='realGameCloseDrawn'){dismissDrawnCard();return;}
  if(a==='realGameViewPlacement'){placementOpen=true;render();return;}
  if(a==='realGameClosePlacement'){dismissPlacement();return;}
  if(a==='realGameResetPick'){dismissPick();return;}
  if(a.startsWith('realGameUseAbility:')){void realGames.useAbility(a.slice('realGameUseAbility:'.length));return;}
  if(a.startsWith('realGameSelectReplace:')){realGames.toggleReplace(Number(a.slice('realGameSelectReplace:'.length)));return;}
  if(a.startsWith('realGamePlacementPosition:')){
   const position=Number(a.slice('realGamePlacementPosition:'.length));
   void realGames.completePlacement({kind:'NewCardPosition',position});return;
  }
  if(a.startsWith('realGamePlacementSide:')){
   const side=a.slice('realGamePlacementSide:'.length);
   const task=realGames.state.context?.replace_placement?.task;
   if((side==='Left'||side==='Right')&&(task==='ChooseMainCardSide'||task==='ChoosePenaltyCardSide'))
    void realGames.completePlacement({kind:task,side});
   return;
  }
  if(a==='realGameConfirmAbility'){void realGames.confirmAbility();return;}
  if(a==='realGameReady'){void realGames.readyUp();return;}
  if(a==='realGameViewReveal'){revealOpen=true;render();return;}
  if(a==='realGameEndAbility'){void realGames.endAbility();return;}
  if(a==='realGameUndoAbility'){void realGames.undoAbility();return;}
  if(a==='realGameCallCabo'){
   if(!realGames.state.context?.legal_actions.includes('CallCabo'))return;
   openGameConfirm({
    title:'呼叫 CABO',
    message:'确认呼叫 CABO？本轮将进入最后行动。',
    confirmLabel:'确认呼叫',
    onApprove:()=>{
     if(realGames.state.context?.legal_actions.includes('CallCabo'))void realGames.callCabo();
    }
   },el);
   return;
  }
  if(a==='realGameConfirmCancel'){dismissGameConfirm();return;}
  if(a==='realGameConfirmApprove'){approveGameConfirm();return;}
  if(a.startsWith('realAbilityPeek:')){realGames.selectPeekTarget(Number(a.slice('realAbilityPeek:'.length)));return;}
  if(a.startsWith('realAbilitySpy:')){
   const [owner,position]=a.slice('realAbilitySpy:'.length).split(':');
   if(owner&&Number.isInteger(Number(position)))realGames.selectSpyTarget(owner,Number(position));
   return;
  }
  if(a.startsWith('realAbilitySwapOwn:')){realGames.selectSwapOwn(Number(a.slice('realAbilitySwapOwn:'.length)));return;}
  if(a.startsWith('realAbilitySwapOther:')){
   const [owner,position]=a.slice('realAbilitySwapOther:'.length).split(':');
   if(owner&&Number.isInteger(Number(position)))realGames.selectSwapOther(owner,Number(position));
   return;
  }
  if(a==='realGameResult'){void realGames.openResult();return;}
  if(a==='realGameCloseResult'){realGames.closeResult();return;}
  if(a==='realGameRefreshResult'){void realGames.refreshResult();return;}
  if(a==='retryRealAuth'){restoreRealSession();return;}
 if(a==='realLogout'){logoutRealSession();return;}
 if(a==='realRoomCreate'&&realAuthState==='authenticated'&&screen==='real-account'){realRooms.createRoom();return;}
 if(a==='realRoomRefresh'&&realAuthState==='authenticated'&&screen==='real-account'){realRooms.refresh();return;}
 if(a==='realRoomCopy'&&realAuthState==='authenticated'&&screen==='real-account'){void copyRealRoomCode(el);return;}
 if(a==='realRoomRecheck'&&realAuthState==='authenticated'&&screen==='real-account'){void realRooms.restore();return;}
 if(a==='realRoomCancel'){dismissRealRoomDialog();return;}
 if(a==='realRoomApprove'){approveRealRoom();return;}
 if(a==='realRoomReady'&&realAuthState==='authenticated'&&screen==='real-account'){
  const me=realRooms.state.view?.members.find(m=>m.account_id===realAccount.id);
  if(me&&!realBusy&&realRooms.allowedMutation('ready'))realRooms.setReady(!me.is_ready);
  return;
 }
 if(a==='realRoomStart'&&realAuthState==='authenticated'&&screen==='real-account'){
  if(!realBusy&&realRooms.allowedMutation('start'))realRooms.startGame();
  return;
 }
 if(a==='realRoomLeave'&&realAuthState==='authenticated'&&screen==='real-account'){confirmRealRoom('leave',undefined,el);return;}
 if(a==='realRoomDisband'&&realAuthState==='authenticated'&&screen==='real-account'){confirmRealRoom('disband',undefined,el);return;}
 if(a.startsWith('realRoomKick:')&&realAuthState==='authenticated'&&screen==='real-account'){
  confirmRealRoom('kick',a.slice('realRoomKick:'.length),el);return;
 }
 if(a==='dismiss'){notice='';render();return;}
});
root.addEventListener('input',e=>{
 if(e.target?.name==='roomCode'&&e.target.closest('form')?.id==='real-room-join-form'){
  realRooms.setJoinCode(e.target.value);return;
 }
 if(e.target?.name==='confirmPassword'||e.target?.name==='password'){
  updatePasswordConfirmation(e.target.closest('form'));
 }
});
root.addEventListener('submit',e=>{
 e.preventDefault();
 const f=e.target,p=Object.fromEntries(new FormData(f));
 if(f.id==='real-room-join-form'){
  if(realAuthState==='authenticated'&&screen==='real-account'){
   realRooms.setJoinCode(p.roomCode);realRooms.joinRoom();
  }
  return;
 }
 if(f.id==='auth-form'){
  if(authMode==='register'){
   updatePasswordConfirmation(f);
   if(!passwordsMatch(p.password,p.confirmPassword)){
    f.elements.namedItem('confirmPassword')?.reportValidity();
    return;
   }
   submitRealRegistration(f,p);
  }else if(authMode==='login'){
   submitRealLogin(f,p);
  }
 }
});
setInterval(updateVerificationCountdown,1000);
// A room socket may have failed to connect or its close notification may be
// missed while the page is backgrounded. Revalidate on return, not by polling.
let roomFocusCheckScheduled=false;
function recheckRoomOnFocus(){
 if(realAuthState!=='authenticated'||!['real-account','real-game'].includes(screen)||realBusy||
    roomFocusCheckScheduled)return;
 roomFocusCheckScheduled=true;
 // Coalesce focus + visibilitychange from the same foreground transition,
 // without suppressing a later real tab return shortly after a Kick.
 Promise.resolve().then(()=>{
  roomFocusCheckScheduled=false;
  if(realAuthState==='authenticated'&&!realBusy){
    if(screen==='real-account')realRooms.verifyOnReturn();
    if(screen==='real-game')realGames.onReturn();
   }
 });
}
window.addEventListener('focus',recheckRoomOnFocus);
if(typeof document.addEventListener==='function'){
 document.addEventListener('visibilitychange',()=>{
  if(document.visibilityState==='visible')recheckRoomOnFocus();
 });
}
window.addEventListener('pagehide',()=>{realRooms.pauseNotifications();realGames.reset({keepLocator:true});});
window.addEventListener('online',()=>{if(screen==='real-game')realGames.onReturn();else if(screen==='real-account'&&realAuthState==='authenticated')realRooms.verifyOnReturn();});
window.addEventListener('pageshow',e=>{if(e.persisted)restoreRealSession();});
render();
restoreRealSession();
