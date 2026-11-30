import { gateway } from './mock.js';
import { assertCompatible, formatRemaining } from './adapter.js';
import { passwordsMatch, passwordConfirmationFeedback, resendSecondsRemaining, VERIFICATION_COOLDOWN_MS } from './registration.js';
import { createAuthApi } from './auth-api.js';
import { createRoomApi } from './room-api.js';
import { createRoomSocket } from './room-ws.js';
import { createRealRoomState } from './real-room-state.js';
import { createGameApi } from './game-api.js';
import { createGameSocket } from './game-ws.js';
import { createRealGameState } from './real-game-state.js';
import { realGameMarkup, timeText } from './real-game-page.js';
import { cardAbility, abilityLegendMarkup } from './card-abilities.js';

const root=document.querySelector('#app');
let view,screen='auth',authMode='login',notice='',busy=false,selected=[],modal=null,request=0;
let verificationCooldownUntil=0;
let verificationRequestPending=false;
// Real cookie-auth state: public Account only, never copied into MockGateway.
let realAuthState='checking', realAccount=null, realAuthError='', realBusy=false;
let realRoomConfirmation=null, realRoomDialogReturnFocus=null;
let activeDialog=null;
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
function closeMockDialog(){
 if(!modal)return;
 modal=null;render();deactivateDialog();
}
function syncOpenDialog(){
 const node=root.querySelector('[data-real-room-dialog] .modal,[data-mock-dialog] .modal');
 if(!node)return;
 if(activeDialog?.node===node)return;
 const real=!!node.closest('[data-real-room-dialog]');
 activateDialog(node,real?()=>dismissRealRoomDialog():closeMockDialog,
  real?realRoomDialogReturnFocus:modal?.returnTarget);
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
 const abilityNode=root.querySelector('[data-real-game-ability-timer]');
 const phase=state.view?.phase;
 const seconds=phase==='InitialPeek'?state.remainingSeconds:
  phase==='PlayerTurn'||phase==='FinalTurns'?state.turnRemainingSeconds:null;
 if(node&&seconds!=null){
  const text='⏱ '+timeText(seconds);
  if(node.textContent!==text)node.textContent=text;
 }
 if(abilityNode&&state.abilityRemainingSeconds!=null){
  const text=timeText(state.abilityRemainingSeconds);
  if(abilityNode.textContent!==text)abilityNode.textContent=text;
 }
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
const btn=(label,action,kind='outline',disabled=false)=>'<button type="button" class="'+kind+'" data-action="'+esc(action)+'" '+(disabled||busy?'disabled':'')+'>'+esc(label)+'</button>';
// Shared blocking/empty state: one clear status, one explanation, visible exits.
// body is trusted markup built in this module, never server text.
function statePanel({tone='info',eyebrow='',title,error='',body='',actions='',busy=false}){
 return '<article class="paper-card state-panel'+(tone==='error'?' state-panel-error':'')+'"'+(busy?' aria-busy="true"':'')+'>'+
  '<span class="state-ornament" aria-hidden="true">'+(tone==='error'?'♧':'♤')+'</span>'+
  '<div class="state-copy"><span class="eyebrow">'+esc(eyebrow)+'</span><h2>'+esc(title)+'</h2>'+
  (error?'<p class="form-feedback state-error" role="alert">'+esc(error)+'</p>':'')+body+'</div>'+
  (actions?'<div class="state-actions">'+actions+'</div>':'')+'</article>';
}
const actions=()=>new Set(view.game?.legalActions||[]);
const nav=x=>{screen=x;selected=[];render();};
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
function shell(inner,cls=''){
 // Mock shell controls must never appear on the real account/Room page.
 const room=['real-account','real-game'].includes(screen)?null:view.room, account=['real-account','real-game'].includes(screen)?null:view.account;
 return '<div class="app-shell"><header class="topbar"><div class="brand"><span class="brand-icon">♤</span>cabo'+(room?'<span class="room-chip">房间 '+esc(room.id)+'</span>':'')+'</div><div class="top-actions"><span class="mock-tag">'+(screen==='real-account'?'真实账号':screen==='real-game'?'真实游戏':screen==='auth'&&(realAuthState==='checking'||realAuthState==='unavailable')?'账号认证':screen==='auth'&&authMode==='login'?'账号登录':screen==='auth'&&(authMode==='register'||authMode==='registered')?'账号注册':'◈ MOCK · 受限演示')+'</span>'+(account?btn('当前房间','lobby','small quiet')+btn('设置','settings','small quiet')+btn('退出','logout','small quiet'):'')+( ['real-account','real-game','auth'].includes(screen)?'':'<span class="connection '+esc(view.connection)+'">● '+({connected:'已连接',disconnected:'已断线','taken-over':'连接已被接管'}[view.connection]||'未连接')+'</span>')+'</div></header>'+(notice?'<div class="notice '+(notice.startsWith('✕')?'error':notice.startsWith('✓')?'success':'')+'" role="'+(notice.startsWith('✕')?'alert':'status')+'">'+esc(notice)+btn('×','dismiss','close')+'</div>':'')+'<main class="main '+cls+'">'+inner+'</main>'+(account?'<aside class="qa-strip" aria-label="Mock 场景"><strong>演示场景</strong>'+['disconnect','reconnect','takeover','reclaim','expireSession'].map((a,i)=>btn(['断线','重连','新设备接管','重新接管','会话过期'][i],a,'small outline')).join('')+'</aside>':'')+'<footer class="footer">一张圆桌，一起 CABO。</footer>'+(modal?'<div class="veil" data-mock-dialog><section class="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title" aria-describedby="modal-message" tabindex="-1"><h2 id="modal-title">'+esc(modal.title)+'</h2><p id="modal-message">'+esc(modal.message)+'</p><div class="button-row"><button type="button" class="outline" data-action="cancelModal" data-modal-cancel>取消</button><button type="button" class="'+(modal.danger?'danger':'primary')+'" data-action="confirmModal">确认</button></div></section></div>':'')+(screen==='real-account'?realRoomDialogMarkup():'')+'</div>';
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
   actions:btn('重新查询当前房间','realRoomRecheck','primary',waiting||realBusy)+
    btn('退出登录','realLogout','outline',realBusy)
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
  const lobbyActions=lobby?'<div class="real-lobby-actions">'
   +(!isHost?'<button type="button" class="primary" data-action="realRoomReady" '+(locked?'disabled':'')+'>'+(me.is_ready?'取消准备':'准备')+'</button>':'')
   +'<button type="button" class="outline" data-action="realRoomLeave" '+(locked?'disabled':'')+'>离开房间</button>'
   +(isHost?'<button type="button" class="primary" data-action="realRoomStart" '+(lobby&&!locked&&realRooms.allowedMutation('start')?'':'disabled'+(startReason?' aria-describedby="real-start-reason"':''))+'>开始游戏</button><button type="button" class="danger" data-action="realRoomDisband" '+(locked?'disabled':'')+'>解散房间</button>':'')
   +'</div>':'';
  return '<section class="real-room-area"><div class="section-heading"><div><span class="eyebrow">房间</span><h2>当前房间</h2></div><button type="button" class="outline" data-action="realRoomRefresh" '+(waiting?'disabled':'')+'>刷新房间</button></div>'
   +pending+error+(r?'<article class="paper-card real-room-card"><div class="room-summary"><div><span class="eyebrow">房间码</span><div class="room-code-row"><strong class="real-room-code">'+esc(r.room_code)+'</strong><button type="button" class="outline real-room-copy" data-action="realRoomCopy" '+(waiting?'disabled':'')+'>复制房间码</button></div><span class="copy-feedback" data-copy-status role="status" aria-live="polite"></span></div><div><span>房间状态</span><strong>'+esc(roomStateLabel(r.state))+'</strong></div><div><span>成员人数</span><strong>'+members.length+' / 4</strong></div></div><p class="hint">房主：'+esc(members.find(m=>m.account_id===r.host_account_id)?.username||'—')+'</p>'+(room.stale?'<p class="real-room-feedback" data-tone="info" role="status">这是上次确认的房间信息，请刷新后核实最新状态。</p>':'')
   +(r.state==='Playing'?'<p class="real-room-feedback" role="status" data-tone="info"><strong>游戏已开始。</strong> '+(knownGame?'游戏信息已同步，可进入游戏。':'游戏信息尚未同步，请刷新房间。')+'</p>'+(knownGame?'<button type="button" class="primary" data-action="realGameResume" '+(room.stale||waiting||room.outcomeUnknown?'disabled':'')+'>进入真实游戏</button>':''):'')
   +'<h3>成员与座位</h3><div class="member-list">'+members.map(m=>'<div class="member" data-room-member="'+esc(m.account_id)+'"><div class="avatar">'+esc(m.username[0]||'?')+'</div><div><strong>'+esc(m.username)+'</strong> '+(m.account_id===realAccount.id?'<span class="gold-chip">你</span>':'')+'<small>座位 '+esc(m.seat_index+1)+'</small></div><div class="member-meta">'+(m.account_id===r.host_account_id?'<span class="gold-chip">房主</span>':'')+'<span class="'+(m.is_ready?'ready':'unready')+'">'+(m.is_ready?'✓ 已准备':'○ 未准备')+'</span>'+(lobby&&isHost&&m.account_id!==me.account_id&&m.account_id!==r.host_account_id?'<button type="button" class="small outline" data-action="realRoomKick:'+esc(m.account_id)+'" '+(locked?'disabled':'')+'>踢出</button>':'')+'</div></div>').join('')+'</div>'+lobbyActions+startReasonMarkup+'</article>'
   :statePanel({tone:'error',eyebrow:'ROOM ACCESS',title:'房间信息暂不可用',error:room.error,
     body:'<p>服务器尚未确认房间访问权限，目前不展示成员。</p><p class="hint">如查询失败，请点击「刷新房间」。网络错误并不代表房间已解散。</p>',
     actions:btn('刷新房间','realRoomRefresh','primary',waiting||realBusy)+btn('退出登录','realLogout','outline',realBusy)}))+'</section>';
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
 return shell('<section class="dashboard real-account-page"><div class="account-hero"><div class="intro"><span class="eyebrow">账号与房间</span><h1>欢迎回来，'+esc(realAccount.username)+'</h1><p>创建或加入房间，和朋友开始一局 CABO。</p></div><aside class="account-strip" aria-label="账号信息"><div class="account-strip-main"><div class="avatar" aria-hidden="true">'+esc(realAccount.username[0]||'?')+'</div><div class="account-strip-copy"><strong>'+esc(realAccount.username)+'</strong><small>'+esc(realAccount.email)+'</small></div><div class="account-strip-actions"><button type="button" class="primary small" data-action="realLogout" '+(realBusy?'disabled':'')+'>退出登录</button>'+btn('进入本地 Mock 演示','enterDemo','outline small',realBusy)+'</div></div><p id="real-auth-feedback" class="hint form-feedback" '+(realAuthError?'data-tone="error" role="alert"':'role="status"')+' aria-live="polite">'+esc(realAuthError)+'</p><p class="hint account-strip-note">Mock 演示使用独立的本地演示身份，不会以真实账号加入房间。</p></aside></div>'+realRoomPanel()+'</section>','dashboard-main');
}
function realAuthLoading(){
 return shell('<section class="auth-stage"><div class="auth-panel" aria-busy="true"><div class="ornament" aria-hidden="true">♤　♧　♤</div><h2>正在检查登录状态…</h2><p class="subtitle" role="status">正在通过服务器恢复会话。</p><p class="hint">此操作只读取账号状态，不会修改任何房间或对局数据。</p></div></section>','auth-main');
}
function realAuthUnavailable(){
 return shell('<section class="auth-stage"><div class="auth-panel"><div class="ornament" aria-hidden="true">♤　♧　♤</div><h2>认证服务暂不可用</h2><p class="form-feedback" data-tone="error" role="alert">'+esc(realAuthError||'无法确认当前登录状态，请稍后重试。')+'</p><button type="button" class="primary full" data-action="retryRealAuth">重试连接</button><div class="demo-entry">'+btn('进入本地 Mock 演示','enterDemo','outline full')+'</div><p class="hint">当前状态未知，并不代表已退出登录；也可以先在本地 Mock 演示中继续体验。</p></div></section>','auth-main');
}
function authentication(){
 if(authMode==='registered')return shell('<section class="auth-stage"><div class="felt-table" aria-hidden="true"><div class="table-line"></div></div><div class="auth-panel"><div class="ornament">♧　♤　♧</div><h1 class="auth-logo">cabo</h1><div class="rule"></div><h2>注册成功</h2><p class="registration-complete" role="status">账号已创建，请返回登录页面使用邮箱和密码登录。</p><button type="button" class="primary full" data-auth="login">返回登录</button></div></section>','auth-main');
 const config={
  login:['入座，开始这一局','欢迎回到 CABO。','登录'],
  register:['加入 CABO 圆桌','设置账号，和朋友一起开局。','验证并注册'],
  forgot:['找回账号访问','仅已验证邮箱可用于邮箱恢复。','发送恢复邮件'],
  verify:['验证邮箱','验证你的邮箱地址。','发送验证邮件'],
  reset:['重置密码','请设置新的密码。','提交重置']
 };
 const [heading,subtitle,submit]=config[authMode];
 const registration=authMode==='register';
 const email=authMode!=='reset'?'<label>邮箱<input type="email" name="email" required autocomplete="email" placeholder="输入可接收邮件的邮箱地址"></label>':'';
 const password=['login','register','reset'].includes(authMode)?'<label>密码<input type="password" name="password" required autocomplete="'+(authMode==='login'?'current-password':'new-password')+'" placeholder="输入密码"></label>':'';
 const confirmation=registration?'<label>确认密码<input type="password" name="confirmPassword" required autocomplete="new-password" placeholder="再次输入密码" aria-describedby="password-confirmation-status"></label><p class="hint password-confirmation-status" id="password-confirmation-status" role="status" aria-live="polite"></p>':'';
 const seconds=resendSecondsRemaining(verificationCooldownUntil);
 const code=registration?'<div class="registration-verification"><label for="registration-code">验证码</label><div class="code-row"><input id="registration-code" name="code" inputmode="numeric" pattern="[0-9]+" autocomplete="one-time-code" required placeholder="输入验证码" aria-describedby="registration-code-status"><button type="button" class="outline" data-action="requestRegistrationCode" '+(seconds>0||verificationRequestPending?'disabled':'')+'>'+(seconds>0?seconds+'秒后重发':verificationRequestPending?'发送中…':'发送验证码')+'</button></div><p class="hint form-feedback" id="registration-code-status" role="status" aria-live="polite"></p></div>':'';
 const nickname=registration?'<label>昵称<input type="text" name="nickname" required autocomplete="nickname" placeholder="设置昵称（不可重复）"></label>':'';
 const authLinks=authMode==='login'
  ?[['register','注册账号'],['forgot','忘记密码？']]
  :[['login','返回登录']];
 const loginDemo=authMode==='login'?'<div class="demo-entry">'+btn('进入本地 Mock 演示','enterDemo','outline full')+'</div>':'';
 return shell('<section class="auth-stage"><div class="felt-table" aria-hidden="true"><div class="table-line"></div><div class="ornamental-deck">♠<small>CABO</small></div></div><div class="auth-panel"><div class="ornament">♧　♤　♧</div><h1 class="auth-logo">cabo</h1><div class="rule"></div><h2>'+heading+'</h2><p class="subtitle">'+subtitle+'</p><form id="auth-form">'+(authMode==='reset'?'<label>恢复凭据<input name="token" required autocomplete="off"></label>':email)+nickname+password+confirmation+code+'<button class="primary full" type="submit" '+(busy?'disabled':'')+'>'+submit+'</button>'+(registration?'<p class="hint form-feedback" id="registration-feedback" role="status" aria-live="polite"></p>':authMode==='login'?'<p class="hint form-feedback" id="login-feedback" role="status" aria-live="polite"></p>':'')+'</form>'+loginDemo+'<div class="auth-bottom">'+authLinks.map(([mode,label])=>'<a href="#'+mode+'" data-auth="'+mode+'">'+label+'</a>').join(' · ')+'</div></div></section>','auth-main');
}
function dashboard(){
 if(!view.room)return shell('<section class="dashboard"><div class="intro"><span class="eyebrow">THE CABO CLUB</span><h1>今晚，围坐一桌。</h1><p>创建圆桌或输入房间编号。每个账号同时最多属于一个 Room。</p></div><div class="lobby-grid"><article class="paper-card"><div class="card-symbol">♤</div><h2>创建房间</h2><p>成为 Host，邀请最多三位朋友。</p>'+btn('创建新房间','createRoom','primary full')+'</article><article class="paper-card"><div class="card-symbol">♧</div><h2>加入房间</h2><p>输入朋友提供的编号。</p><form id="join-form"><label>房间编号<input name="code" required placeholder="例如 042"></label><button type="submit" class="primary full">加入房间</button></form></article></div></section>','dashboard-main');
 const r=view.room,me=r.members.find(m=>m.id==='demo-me'),host=!!me?.host,playing=r.state==='Playing';
 if(r.state==='Closed')return shell('<section class="blocked paper-card"><h1>房间已关闭</h1><p>Room Closed 不再接纳成员。</p>'+btn('返回大厅','clearClosed','primary')+'</section>');
 return shell('<section class="lobby-page"><div class="section-heading"><div><span class="eyebrow">ROOM · '+esc(r.id)+'</span><h1>'+(playing?'游戏进行中':'围桌等候朋友')+'</h1><p>'+(playing?'普通 Leave 不合法，返回已授权游戏。':'2–4 名玩家可以开局；非 Host 需要 Ready。')+'</p></div><span class="status-pill">'+r.state+'</span></div><div class="lobby-layout"><div class="paper-card seats"><div class="card-title"><h2>房间成员</h2><span>'+r.members.length+' / 4</span></div><div class="member-list">'+r.members.map((m,i)=>'<div class="member"><div class="avatar">'+esc(m.name[0])+'</div><div><strong>'+esc(m.name)+'</strong><small>座位 '+(i+1)+' · ID '+esc(m.id)+'</small></div><div class="member-meta">'+(m.host?'<span class="gold-chip">HOST</span>':'<span class="'+(m.ready?'ready':'unready')+'">'+(m.ready?'✓ 已准备':'○ 未准备')+'</span>')+(host&&!m.host?btn('移除','kick:'+m.id,'small outline'):'')+'</div></div>').join('')+'</div>'+(!playing&&host?btn('载入演示对手','addDemoMembers','outline full'):'')+'</div><div class="paper-card lobby-aside"><div class="card-symbol">♠</div><h2>'+(playing?'返回当前游戏':'准备好了吗？')+'</h2><p>Host Start 需要 2–4 名玩家，且所有非 Host 已 Ready。</p>'+(playing?btn('返回当前游戏','game','primary full'):host?btn('开始游戏','start','primary full',r.members.length<2||r.members.some(m=>!m.host&&!m.ready)):btn(me?.ready?'取消准备':'我已准备','toggleReady','primary full'))+(!playing?btn('离开房间','leave','outline full')+(host?btn('解散房间','disband','danger full'):''):'')+'</div></div></section>','lobby-main');
}
function abilityBadge(ability){
 return '<span class="card-ability" aria-hidden="true"><b>'+esc(ability.name)+'</b><small>'+esc(ability.label)+'</small></span>';
}
function card(c,i,owner,selectable){
 const own=owner==='demo-me',privateReveal=own&&view.privateResult?.purpose==='initial'&&view.privateResult.position===i;
 const face=c.faceUp||privateReveal,v=c.faceUp?c.value:privateReveal?view.privateResult.value:null;
 const ability=face?cardAbility(v):null;
 const description=face?'牌面 '+esc(v)+(ability?'，'+ability.name+' 功能：'+esc(ability.effect):''):'背面';
 const title=ability?' title="'+esc(ability.name+'：'+ability.effect)+'"':'';
 return '<button type="button" class="playing-card '+(face?'face-up':'face-down')+(ability?' has-ability':'')+(own&&selected.includes(i)?' selected':'')+'" data-action="'+(selectable?'card:'+i:'noop')+'" '+(selectable?'':'disabled')+' aria-label="第 '+(i+1)+' 张牌，'+description+'"'+title+'>'+
  '<span class="card-corner">'+(face?esc(v):'✦')+'</span><span class="card-center">'+(face?esc(v):'CABO')+'</span>'+
  (ability?abilityBadge(ability):'<span class="card-corner bottom">'+(face?esc(v):'✦')+'</span>')+'</button>';
}
function results(g){
 if(g.state==='Aborted')return '<section class="result-card"><h1>本局已中止</h1><p>原因：'+esc(g.result?.reason)+'。活动轮次无分数、无赢家。</p>'+btn('返回 Lobby','lobby','primary')+'</section>';
 return '<section class="result-card"><h1>这一局，圆满落幕</h1><p><strong>以下为非权威示意成绩</strong>，并非完整 CABO 裁决。</p><div class="scoreboard">'+g.result.scores.map(s=>'<div><span>'+esc(g.players.find(p=>p.id===s.id)?.name||s.id)+'</span><b>'+s.score+'</b></div>').join('')+'</div>'+btn('返回 Lobby','lobby','primary')+'</section>';
}
function controls(g){
 const legal=actions(),has=a=>legal.has(a);
 if(g.phase==='InitialReveal')return '<div><span class="eyebrow">INITIAL REVEAL</span><h2>选择最多两张不同的初始牌</h2><p>已查看 '+g.revealCount+' / 2 · 共享 45 秒；查看两张不自动结束。</p></div><div class="action-buttons">'+btn('结束初始查看','endReveal','primary',!has('endReveal'))+'</div>';
 if(g.turnStep==='waiting')return '<div><span class="eyebrow">等待其他玩家</span><h2>'+(g.phase==='FinalTurns'?'FinalTurns 已开启':'等待服务器权威 View')+'</h2><p>'+(g.finalOrder.length?'剩余顺序：'+esc(g.finalOrder.join(' → ')):'本 Mock 不模拟其他玩家实时行动。')+'</p></div>'+btn('查看示意结算','completeDemoGame');
 if(g.turnStep==='action')return '<div><span class="eyebrow">YOUR TURN</span><h2>选择行动</h2><p>选择抽牌来源或在正常回合起点呼叫 CABO。</p></div><div class="action-buttons">'+btn('从抽牌堆抽牌','draw','primary',!has('draw'))+btn('取弃牌堆顶牌','takeDiscard','outline',!has('takeDiscard'))+btn('呼叫 CABO','cabo','gold',!has('cabo'))+'</div>';
 if(g.turnStep==='card')return '<div><span class="eyebrow">CARD DECISION</span><h2>当前牌 '+esc(g.drawnValue)+'</h2><p>'+(g.drawnSource==='discard'?'弃牌堆取牌只能 Replace。':'可弃掉、单牌 Replace 或使用合法能力。')+' 选中自己一张牌。</p></div><div class="action-buttons">'+btn('确认替换','replace','primary',!has('replace')||selected.length!==1)+btn('弃掉抽到的牌','discard','outline',!has('discard'))+btn('使用能力','ability','gold',!has('ability'))+'</div>';
 if(g.turnStep==='ability')return '<div><span class="eyebrow">ABILITY</span><h2>特殊能力</h2><p>能力原截止：<strong id="ability-timer" data-deadline="'+esc(g.abilityDeadline)+'">'+formatRemaining(g.abilityDeadline)+'</strong>。秘密目标和 Swap 需正式服务器授权。</p></div><div class="action-buttons">'+btn('选择目标（受限）','targetAbility','outline',!has('targetAbility'))+btn('结束能力','endAbility','primary',!has('endAbility'))+btn('撤销本次能力弃牌','undoAbility','outline',!has('undoAbility'))+'</div>';
 return '<p>等待权威同步，受限 Mock 不模拟复杂超时裁决。</p>';
}
function game(){
 if(!view.game||!view.room)return dashboard();
 const g=view.game,self=g.players.find(p=>p.id==='demo-me'),opponents=g.players.filter(p=>p.id!=='demo-me'),legal=actions();
 return shell('<div class="game-shell"><div class="game-header"><div><span class="eyebrow">GAME · ROUND '+g.round+'</span><h1>'+esc(g.state==='Completed'?'最终成绩':g.state==='Aborted'?'游戏已中止':g.phase==='InitialReveal'?'初始查看手牌':g.phase==='FinalTurns'?'最后行动阶段':'回合进行中')+'</h1></div><div class="game-meta"><span class="phase-chip">'+esc(g.phase)+'</span><span class="timer" id="timer" data-deadline="'+(g.deadline||'')+'">⏱ '+formatRemaining(g.deadline)+'</span></div></div>'+(['Completed','Aborted'].includes(g.state)?results(g):'<div class="table-zone"><div class="game-felt"><div class="felt-outline"></div><div class="top-players">'+opponents.map((p,i)=>'<div class="opponent pos-'+i+'"><div class="opponent-name"><span class="player-bubble">'+esc(p.name[0])+'</span><strong>'+esc(p.name)+'</strong>'+(g.actingPlayerId===p.id?'<span class="turn-mark">行动中</span>':'')+'</div><div class="mini-hand">'+p.hand.map((c,j)=>card(c,j,p.id,false)).join('')+'</div><small>'+p.hand.length+' 张牌</small></div>').join('')+'</div><div class="piles"><div class="pile-slot"><button data-action="draw" class="deck '+(legal.has('draw')?'interactive':'')+'" '+(!legal.has('draw')?'disabled':'')+'><span>CABO</span></button><span>抽牌堆 · '+g.drawCount+'</span></div><div class="pile-slot"><button data-action="takeDiscard" class="deck discarded '+(legal.has('takeDiscard')?'interactive':'')+'" '+(!legal.has('takeDiscard')?'disabled':'')+'><span>'+esc(g.discardTop??'—')+'</span></button><span>弃牌堆 · 顶牌</span></div></div><div class="self-seat"><div class="self-name"><span class="player-bubble">你</span><strong>'+esc(self?.name)+'</strong>'+(g.actingPlayerId==='demo-me'?'<span class="turn-mark">你的回合</span>':'')+'</div><div class="self-hand">'+self.hand.map((c,i)=>card(c,i,'demo-me',g.phase==='InitialReveal'?legal.has('reveal')&&g.revealCount<2:legal.has('replace'))).join('')+'</div><small>'+self.hand.length+' 张牌</small></div></div></div>'+abilityLegendMarkup+'<section class="action-panel" aria-live="polite">'+controls(g)+'</section>')+'</div>','game-main');
}
function settings(){
 if(view.room?.state==='Playing')return shell('<section class="paper-card blocked"><h1>你正在游戏中</h1><p>普通展示名、邮箱、改密及注销均被限制。必要的安全恢复不受阻止。</p>'+btn('返回当前游戏','game','primary')+btn('退出当前会话','logout')+'</section>');
 const a=view.account;
 return shell('<section class="settings-page"><div class="section-heading"><h1>账号设置</h1></div><div class="settings-grid"><article class="paper-card"><h2>账号信息</h2><div class="data-line"><span>注册名 / 游戏展示名</span><strong>'+esc(a.name)+'</strong></div><div class="data-line"><span>邮箱</span><strong>'+esc(a.email)+'</strong></div><div class="data-line"><span>验证</span><strong>'+(a.verified?'已验证':'未验证（需完成验证）')+'</strong></div><form id="name-form"><label>修改注册名<input name="name" required value="'+esc(a.name)+'"></label><p class="hint">新名称必须全局唯一。当前 Mock 仅演示名称冲突和更名失败；正式修改由服务端确认。</p><button class="primary full">保存注册名</button></form></article><article class="paper-card"><h2>账号安全</h2><p>敏感变更需要服务器重新认证及邮箱验证。</p>'+btn('修改邮箱','changeEmail','outline full')+btn('修改密码','changePassword','outline full')+btn('发送验证邮件','requestVerification','outline full')+'<div class="rule"></div><h3>注销账号</h3><p>必须先独立完成合法 Leave，再另行提交注销。</p>'+(view.room?btn('前往 Room 先 Leave','lobby','outline full'):'')+btn('申请注销','deleteAccount','danger full',!!view.room&&view.room.state!=='Closed')+'</article></div></section>','settings-main');
}
function render(){
 if(screen==='real-game'&&realAuthState==='authenticated'){
  root.innerHTML=shell(realGameMarkup(realGames.state),'game-main');return;
 }
 view=assertCompatible(gateway.snapshot());
 if(realAuthState==='checking'){root.innerHTML=realAuthLoading();return;}
 if(screen==='auth'&&realAuthState==='unavailable'){root.innerHTML=realAuthUnavailable();return;}
 if(screen==='auth'&&realAuthState==='authenticated')screen='real-account';
 if(screen==='real-account'&&realAuthState!=='authenticated')screen='auth';
 if(screen==='real-account'){
  if(!realBusy)realRooms.resumeNotifications();
  root.innerHTML=realAccountPage();syncOpenDialog();return;
 }
 if(!view.account&&screen!=='auth')screen='auth';
 if(screen==='game'&&!view.game)screen='lobby';
 root.innerHTML=screen==='auth'?authentication():screen==='game'?game():screen==='settings'?settings():dashboard();
 syncOpenDialog();
}
function confirm(title,message,command,payload={},danger=false,returnTarget=document.activeElement){modal={title,message,command,payload,danger,returnTarget};render();}
async function send(command,payload={}){
 if(busy)return;
 busy=true;render();
 try{
  const result=await gateway.send(command,payload,'ui-'+(++request));
  notice=(result.status==='Accepted'?'✓ ':'✕ ')+result.message+(result.code?' · '+result.code:'');
  if(result.status==='Accepted'){
   if(['enterDemo','login'].includes(command)){
    if(command==='enterDemo')realRooms.pauseNotifications();
    screen='lobby';
   }
   if(['start','reclaim','completeDemoGame'].includes(command))screen='game';
   if(['createRoom','joinRoom','leave','disband','clearClosed'].includes(command))screen='lobby';
   if(['logout','expireSession'].includes(command))screen='auth';
   selected=[];
  }
 }catch(e){notice='操作结果不确定，请同步权威 View：'+e.message;}
 finally{busy=false;render();}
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
// Real registration is deliberately separate from the Mock Gateway and its
// session/Room state. Form values remain in the DOM on errors for correction.
// Keep feedback close to the relevant field, with a clear visual state.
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
 if(link){e.preventDefault();authMode=link.dataset.auth;notice='';render();return;}
 const el=e.target.closest('[data-action]');if(!el||el.disabled)return;
 const a=el.dataset.action;
 if(a==='noop')return;
 if(a==='requestRegistrationCode'){requestRealRegistrationCode(el);return;}
 if(a==='realGameRefresh'){void realGames.sync();return;}
  if(a==='realGameRetry'){void realGames.retry();return;}
  if(a==='realGameEnd'){const s=realGames.state;const me=s.view?.players.find(p=>p.account_id===s.view.viewer_account_id);if(me&&me.initial_peek_confirmed_positions.length<2&&!window.confirm('剩余查看机会将作废，确认结束？'))return;void realGames.complete();return;}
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
  if(a==='realGameEndAbility'){void realGames.endAbility();return;}
  if(a==='realGameUndoAbility'){void realGames.undoAbility();return;}
  if(a==='realGameCallCabo'){
   if(!realGames.state.context?.legal_actions.includes('CallCabo'))return;
   if(window.confirm('确认呼叫 CABO？本轮将进入最后行动。'))void realGames.callCabo();
   return;
  }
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
 if(a==='cancelModal'){closeMockDialog();return;}
 if(a==='confirmModal'){const m=modal;if(!m)return;modal=null;render();deactivateDialog();send(m.command,m.payload);return;}
 if(['lobby','game','settings'].includes(a)){nav(a);return;}
 if(a.startsWith('card:')){const i=Number(a.slice(5));if(view.game?.phase==='InitialReveal')send('reveal',{index:i});else{selected=selected.includes(i)?[]:[i];render();}return;}
 if(a.startsWith('kick:')){confirm('移除成员','Playing Kick 将 Aborted 当前 Game。','kick',{memberId:a.slice(5)},true,el);return;}
 if(a==='disband'){confirm('解散房间','关闭 Room 不可撤销；当前 Game 可能中止。','disband',{},true,el);return;}
 if(a==='leave'){confirm('离开房间','Leave 与注销是两项独立正式请求。','leave',{},false,el);return;}
 if(a==='cabo'){confirm('呼叫 CABO','将结束本次正常 Turn 并进入 FinalTurns。','cabo',{},false,el);return;}
 if(a==='endReveal'&&view.game?.revealCount<2){confirm('提前结束查看','剩余机会将作废，是否继续？','endReveal',{},false,el);return;}
 if(a==='deleteAccount'){confirm('申请注销','受限 Mock 不实际注销账号。','deleteAccount',{},true,el);return;}
 if(a==='toggleReady'){send('ready',{ready:!view.room.members.find(m=>m.id==='demo-me')?.ready});return;}
 if(a==='replace'){send('replace',{positions:[...selected]});return;}
 send(a);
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
  }
  if(authMode==='register'){submitRealRegistration(f,p);return;}
  if(authMode==='login'){submitRealLogin(f,p);return;}
  send(({forgot:'requestRecovery',verify:'requestVerification',reset:'resetPassword'})[authMode]||authMode,p);
 }
 if(f.id==='join-form')send('joinRoom',p);
 if(f.id==='name-form')send('changeName',p);
});
setInterval(()=>{
 const updated=gateway.snapshot();
 if(updated.game?.phase!==view.game?.phase||updated.game?.turnStep!==view.game?.turnStep||updated.session!==view.session){render();return;}
 root.querySelectorAll('[data-deadline]').forEach(el=>{const d=Number(el.dataset.deadline)||null;el.textContent=(el.id==='timer'?'⏱ ':'')+formatRemaining(d);});
 updateVerificationCountdown();
},500);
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
window.addEventListener('keydown',e=>{if(!['real-account','real-game'].includes(screen)&&e.altKey&&e.shiftKey&&e.key.toLowerCase()==='m'){e.preventDefault();confirm('模拟新设备接管','旧连接会停止接受受保护操作。','takeover');}});
render();
restoreRealSession();
