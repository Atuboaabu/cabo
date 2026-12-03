/** Real GameView renderer using the existing Mock table's visual vocabulary.
 * Private values are read only from the authorized ephemeral overlay.
 * No Mock state, actions, round number or game rules are imported here.
 */
import {cardAbility} from './card-abilities.js';
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const button=(label,action,kind='outline',disabled=false,pressed=null)=>'<button type="button" class="'+kind+'" data-action="'+esc(action)+'" '+(disabled?'disabled':'')+
 (pressed===null?'':' aria-pressed="'+(pressed?'true':'false')+'"')+'>'+esc(label)+'</button>';
// Blocking states always pair a status with a concrete next step, so a failed
// read never traps the player on the table or the result page.
function statePanel({tone='info',eyebrow,title,error='',body='',actions='',busy=false}){
 return '<section class="paper-card blocked state-panel'+(tone==='error'?' state-panel-error':'')+'"'+(busy?' aria-busy="true"':'')+'>'+
  '<span class="state-ornament" aria-hidden="true">'+(tone==='error'?'♧':'♤')+'</span>'+
  '<div class="state-copy"><span class="eyebrow">'+esc(eyebrow)+'</span><h2>'+esc(title)+'</h2>'+
  (error?'<p class="form-feedback state-error" role="alert">'+esc(error)+'</p>':'')+body+'</div>'+
  (actions?'<div class="state-actions">'+actions+'</div>':'')+'</section>';
}
export const timeText=seconds=>{
 const n=Math.max(0,Math.ceil(seconds||0));
 return String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0');
};
const phaseLabel=phase=>({RoundIntermission:'等待下一轮',InitialPeek:'初始查看',PlayerTurn:'玩家回合',FinalTurns:'最后行动',Settling:'轮次结算'}[phase]||phase);
const abilityName=type=>({Peek:'Peek',Spy:'Spy',Swap:'Swap'}[type]||type);
function abilityBadge(ability,accessible=false){
 return '<span class="card-ability"'+(accessible?'':' aria-hidden="true"')+'><b>'+esc(ability.name)+'</b><small>'+esc(ability.label)+'</small></span>';
}
function drawnCardFace(value){
 const ability=cardAbility(value);
 return '<div class="playing-card face-up drawn-card-face'+(ability?' has-ability':'')+'" aria-hidden="true">'+
  '<span class="drawn-card-number">'+esc(value)+'</span>'+
  (ability?'<span class="drawn-card-ability">'+esc(ability.name)+'</span>':'')+'</div>';
}
function drawnCardOverlay(s){
 const c=s.context;
 if(!c||c.decision_type!=='HandleMainCard'||s.command||s.outcomeUnknown)return '';
 const fromDraw=c.main_card?.source==='DrawPile';
 const value=fromDraw?s.currentActionValue:c.main_card?.value;
 if(!Number.isInteger(value))return '';
 const ability=cardAbility(value);
 const turnExpired=s.turnRemainingSeconds===0;
 // The ability belongs to the drawn card, so the card's fates are offered together.
 const abilityAction=fromDraw&&ability&&c.legal_actions.includes('Use'+ability.name)?
  button('弃掉并发动 '+ability.name,'realGameUseAbility:'+ability.name,'gold',turnExpired):'';
 const plainDiscard=fromDraw&&c.legal_actions.includes('DiscardDrawPileCard')?
  button('直接弃掉，不发动功能','realGameDiscardDrawn',abilityAction?'outline':'primary',turnExpired):'';
 const title=fromDraw?'抽到的牌':'弃牌堆顶牌';
 return '<div class="veil" data-real-game-drawn><section class="modal drawn-card-modal" role="dialog" aria-modal="true" aria-labelledby="drawn-card-title" tabindex="-1">'+
  '<div class="drawn-card-stage">'+drawnCardFace(value)+'</div>'+
  '<div class="modal-copy"><h2 id="drawn-card-title">'+esc(title)+'</h2>'+
  '<div class="button-row">'+abilityAction+plainDiscard+
  '<button type="button" class="quiet" data-action="realGameCloseDrawn" data-modal-cancel>收起，先看手牌</button></div></div>'+
  '</section></div>';
}
function revealOverlay(s){
 const c=s.context;
 if(!c||c.decision_type!=='ObserveAbilityReveal')return '';
 const r=c.ability_reveal;
 const owner=playerName(s.view,r.target_owner_account_id);
 const value=s.abilityReveal?.value;
 const hasCard=Number.isInteger(value);
 const expired=s.abilityRemainingSeconds===0;
 const locked=!!s.command||s.outcomeUnknown;
 const alert=s.error||s.outcomeUnknown?'<p class="modal-alert" role="alert">'+esc(s.error||'操作结果未知，请重试原请求。')+'</p>':'';
 return '<div class="veil" data-real-game-reveal><section class="modal drawn-card-modal reveal-modal'+(hasCard?'':' pending')+'" role="dialog" aria-modal="true" aria-labelledby="reveal-title" tabindex="-1">'+
  (hasCard?'<div class="drawn-card-stage">'+drawnCardFace(value)+'</div>':'')+
  '<div class="modal-copy"><h2 id="reveal-title">'+esc(abilityName(r.ability_type)+' 查看结果')+'</h2>'+
  (hasCard?'<p class="reveal-target">'+esc(owner)+' · 第 '+(r.target_position+1)+' 张牌</p>'+
   '<p class="modal-note">查看结束后本回合结束。</p>'
   :'<p class="modal-note" role="status">正在读取私人查看结果…</p>')+alert+
  '<div class="button-row"><button type="button" class="primary" data-action="realGameEndAbility" data-modal-cancel '+
  (locked||expired?'disabled':'')+'>结束查看</button></div></div>'+
  '</section></div>';
}
function matches(list,ownerId,position){
 return Array.isArray(list)&&list.some(t=>t.owner_account_id===ownerId&&t.position===position);
}
function playerName(g,id){
 return g.players.find(p=>p.account_id===id)?.username||'玩家';
}
function swapNoticeMarkup(g,me,n){
 if(!n)return '';
 const actor=esc(n.actorAccountId===me.account_id?'你':playerName(g,n.actorAccountId));
 const other=esc(n.otherOwnerAccountId===me.account_id?'你':playerName(g,n.otherOwnerAccountId));
 return '<div class="swap-notice" role="status">'+actor+' 与 '+other+' 交换了牌 · '+
  actor+' 第 '+(n.ownPosition+1)+' 张 ↔ '+other+' 第 '+(n.otherPosition+1)+' 张</div>';
}
function publicAbilityMark(g,p){
 const a=g.active_ability;
 if(!a||a.target_owner_account_id!==p.account_id)return '';
 return '<span class="public-ability-mark">'+esc(abilityName(a.ability_type))+' 公开目标 · 第 '+(a.target_position+1)+' 张</span>';
}
function cardMarkup(card,{own,ownerId,s,g,me,initialActive,confirmed,initialCount,settling}){
 const c=s.context,a=c?.ability_targets,sel=s.abilitySelection;
 const locked=!!s.command||s.outcomeUnknown;
 const turnExpired=s.turnRemainingSeconds===0;
 const abilityExpired=s.abilityRemainingSeconds===0;
 const canAct=!!c&&!locked&&!turnExpired&&g.active_turn?.acting_account_id===me.account_id;
 const publicFace=!settling&&card.face_up===true;
 const privateFace=!settling&&initialActive&&own&&!card.face_up&&s.privateCards.has(card.position);
 const face=publicFace||privateFace;
 const value=publicFace?card.value:privateFace?s.privateCards.get(card.position):null;
 const ability=face?cardAbility(value):null;
 const publicTarget=!!g.active_ability&&g.active_ability.target_owner_account_id===ownerId&&
  g.active_ability.target_position===card.position;
 const swapFlash=!!s.swapNotice&&(
  (ownerId===s.swapNotice.actorAccountId&&card.position===s.swapNotice.ownPosition)||
  (ownerId===s.swapNotice.otherOwnerAccountId&&card.position===s.swapNotice.otherPosition));
 let action='',selectable=false,selected=false,targetLabel='';
 if(initialActive&&own&&!card.face_up&&!confirmed.has(card.position)&&initialCount<2&&!locked){
  action='realPeek:'+card.position;selectable=true;
 }else if(canAct&&c.decision_type==='HandleMainCard'&&own&&matches(c.replace_targets,me.account_id,card.position)){
  action='realGameSelectReplace:'+card.position;selectable=true;selected=s.replaceSelection.includes(card.position);
 }else if(canAct&&c.decision_type==='ChooseAbilityTarget'&&a&&!abilityExpired){
  if(a.ability_type==='Peek'&&own&&matches(a.peek_candidates,ownerId,card.position)){
   action='realAbilityPeek:'+card.position;selectable=true;targetLabel='Peek 目标';
   selected=sel?.type==='Peek'&&sel.position===card.position;
  }else if(a.ability_type==='Spy'&&!own&&matches(a.spy_candidates,ownerId,card.position)){
   action='realAbilitySpy:'+ownerId+':'+card.position;selectable=true;targetLabel='Spy 目标';
   selected=sel?.type==='Spy'&&sel.ownerAccountId===ownerId&&sel.position===card.position;
  }else if(a.ability_type==='Swap'&&own&&matches(a.swap_own_candidates,ownerId,card.position)){
   action='realAbilitySwapOwn:'+card.position;selectable=true;targetLabel='Swap 己方目标';
   selected=sel?.type==='Swap'&&sel.ownPosition===card.position;
  }else if(a.ability_type==='Swap'&&!own&&matches(a.swap_other_candidates,ownerId,card.position)){
   action='realAbilitySwapOther:'+ownerId+':'+card.position;selectable=true;targetLabel='Swap 对方目标';
   selected=sel?.type==='Swap'&&sel.otherOwnerAccountId===ownerId&&sel.otherPosition===card.position;
  }
 }
 let description;
 if(settling)description='结算中牌面隐藏';
 else if(publicFace)description='牌面 '+value+(ability?'，'+ability.name+' 功能：'+ability.effect:'');
 else if(privateFace)description='私人查看牌面';
 else description='背面';
 if(own&&confirmed.has(card.position))description+='，已查看';
 if(publicTarget)description+='，当前公开能力目标';
 if(selectable)description+='，可选择'+(targetLabel?'为'+targetLabel:'');
 const swapRole=selected&&sel?.type==='Swap'?(own?'selected-own':'selected-other'):'';
 const pickGlyph=selected?(sel?.type==='Swap'?(own?'己':'对'):'✓'):'';
 if(selected)description+='，已选中'+(sel?.type==='Swap'?'为交换目标':'');
 const publicTitle=publicFace&&ability?' title="'+esc(ability.name+'：'+ability.effect)+'"':'';
 const aria=privateFace?'':' aria-label="第 '+(card.position+1)+' 张牌，'+description+'"';
 return '<button type="button" class="playing-card '+(face?'face-up':'face-down')+(privateFace?' private-face':'')+
  (ability?' has-ability':'')+(selectable?' selectable':'')+(selected?' selected':'')+(swapRole?' '+swapRole:'')+
  (own&&confirmed.has(card.position)?' peek-confirmed':'')+(publicTarget?' public-ability-target':'')+
  (swapFlash?' swap-flash':'')+
  '" '+(selectable?'data-action="'+esc(action)+'" aria-pressed="'+(selected?'true':'false')+'"':'disabled')+
  aria+publicTitle+'>'+
  (privateFace?'<span class="sr-only">第 '+(card.position+1)+' 张牌，私人查看：</span>':'')+
  '<span class="card-corner" aria-hidden="true">'+(face?esc(value):'✦')+'</span><span class="card-center">'+(face?esc(value):'CABO')+
  '</span>'+(ability?abilityBadge(ability,privateFace):'<span class="card-corner bottom" aria-hidden="true">'+(face?esc(value):'✦')+'</span>')+
  (pickGlyph?'<span class="pick-badge" aria-hidden="true">'+pickGlyph+'</span>':'')+'</button>';
}
function abilityActions(s,c,a){
 const locked=!!s.command||s.outcomeUnknown;
 const expired=s.turnRemainingSeconds===0||s.abilityRemainingSeconds===0;
 let actions=button('结束能力','realGameEndAbility','outline',locked||expired);
 if(c.legal_actions.includes('UndoAbilityDiscard'))
  actions+=button('撤销本次能力弃牌','realGameUndoAbility','quiet',locked||expired);
 return actions;
}
export function abilityPickComplete(a,sel){
 if(!a||!sel||sel.type!==a.ability_type)return false;
 if(a.ability_type==='Peek')return sel.position!=null;
 if(a.ability_type==='Spy')return !!sel.ownerAccountId&&sel.position!=null;
 return Number.isInteger(sel.ownPosition)&&!!sel.otherOwnerAccountId&&Number.isInteger(sel.otherPosition);
}
function pickLabel(type){
 return type==='Peek'?'确认查看自己这张':type==='Spy'?'确认查看对方这张':'确认交换这两张';
}
function pickLines(g,a,sel){
 if(a.ability_type==='Peek')return ['自己 · 第 '+(sel.position+1)+' 张牌'];
 if(a.ability_type==='Spy')return [playerName(g,sel.ownerAccountId)+' · 第 '+(sel.position+1)+' 张牌'];
 return ['自己 · 第 '+(sel.ownPosition+1)+' 张牌',
  playerName(g,sel.otherOwnerAccountId)+' · 第 '+(sel.otherPosition+1)+' 张牌'];
}
function seatStrip(s,g,me,{initial,active,turnExpired,confirmed}){
 const c=s.context,locked=!!s.command||s.outcomeUnknown,sel=s.abilitySelection;
 const count=s.replaceSelection.length;
 const mine=g.active_turn?.acting_account_id===me.account_id;
 const timer=seconds=>'<span class="strip-timer" data-real-game-ability-timer role="timer">'+esc(timeText(seconds))+'</span>';
 if(initial){
  if(me.initial_peek_completed)return '';
  const ending=s.command?.scope==='initial'&&s.command.kind==='end';
  if(!active&&!ending)return '';
  if(ending)return strip('正在结束初始查看…',button('结束中…','realGameEnd','primary',true));
  const seen=confirmed.size;
  return strip('点击自己的手牌查看，最多两张不同的牌 · 已查看 '+seen+' / 2 · 剩余 '+Math.max(0,2-seen)+' 次。',
   button('结束初始查看','realGameEnd','primary',locked||turnExpired));
 }
 // Final-turn info lives in the header's CABO slot; the strip stays reserved
 // for the acting player's own step prompts.
 if(!mine||!c)return '';
 if(c.decision_type==='HandleMainCard'){
  const fromDraw=c.main_card?.source==='DrawPile';
  const cardValue=fromDraw?s.currentActionValue:c.main_card?.value;
  const hasCard=Number.isInteger(cardValue);
  const wantsReplace=count>0;
  let actions='';
  if(hasCard)actions+='<button type="button" class="outline" data-action="realGameViewDrawn" aria-haspopup="dialog" '+(locked||turnExpired?'disabled':'')+'>查看这张牌</button>';
  if(fromDraw&&c.legal_actions.includes('DiscardDrawPileCard'))
   actions+=button('弃掉抽到的牌 · 不发动功能','realGameDiscardDrawn',wantsReplace?'outline':'primary',locked||turnExpired);
  if(wantsReplace)
   actions+=button(count===1?'替换选中的 1 张':'替换选中的 '+count+' 张','realGameReplaceSelected','primary',
    (count>1&&!c.legal_actions.includes('MultiCardReplace'))||locked||turnExpired);
  if(wantsReplace)actions+=button('清除选择','realGameClearSelection','quiet',locked);
  const note=hasCard?'点击自己的手牌选择要替换的牌'+(wantsReplace?' · 已选 '+count+' 张':'')
   :locked?'操作已提交，私人牌值已隐藏。':'正在读取抽到的牌，读取后会弹出牌面。';
  return strip(note,actions);
 }
 if(c.decision_type==='HandleReplacePlacement')
  return strip('请先确认这张牌放回的位置与方向。',
   button('完成放置','realGameViewPlacement','primary',locked||turnExpired));
 if(c.decision_type==='ChooseAbilityTarget'){
  const a=c.ability_targets;
  if(!a)return '';
  const swapping=a.ability_type==='Swap';
  let pick='';
  if(swapping&&sel?.type==='Swap'){
   const ownPicked=Number.isInteger(sel.ownPosition);
   const otherPicked=!!sel.otherOwnerAccountId&&Number.isInteger(sel.otherPosition);
   pick=ownPicked||otherPicked
    ?' · 已选 '+(ownPicked?'自己第 '+(sel.ownPosition+1)+' 张':'')+(ownPicked&&otherPicked?'、':'')+
     (otherPicked?esc(playerName(g,sel.otherOwnerAccountId))+' 第 '+(sel.otherPosition+1)+' 张':'')+
     (ownPicked&&otherPicked?'':'，再选'+(ownPicked?'对方':'自己')+'一张')
    :' · 选自己一张、对方一张，顺序不限';
  }
  const note='在牌桌上点击要'+(swapping?'交换':'查看')+'的牌'+pick+
   (s.abilityRemainingSeconds!=null?' · 能力剩余 '+timer(s.abilityRemainingSeconds):'')+'。';
  return strip(note,abilityActions(s,c,a));
 }
 if(c.decision_type==='ObserveAbilityReveal'){
  const hasReveal=Number.isInteger(s.abilityReveal?.value);
  const note=(hasReveal?'牌面已弹出；结束查看后本回合结束。':'正在读取私人查看结果，或授权已结束。')+
   (s.abilityRemainingSeconds!=null?' 剩余 '+timer(s.abilityRemainingSeconds):'');
  return strip(note,
   (hasReveal?button('查看牌面','realGameViewReveal','outline',locked||turnExpired):'')+
   button('结束查看','realGameEndAbility','primary',locked||turnExpired||s.abilityRemainingSeconds===0));
 }
 return '';
}
function strip(note,actions=''){
 if(!note&&!actions)return '';
 return '<div class="seat-strip"><div class="strip-copy"><p class="strip-note">'+note+'</p></div>'+
  (actions?'<div class="strip-actions">'+actions+'</div>':'')+'</div>';
}
function confirmAbilityOverlay(s){
 const c=s.context;
 if(!c||c.decision_type!=='ChooseAbilityTarget')return '';
 const a=c.ability_targets,sel=s.abilitySelection;
 if(!a||!abilityPickComplete(a,sel))return '';
 const locked=!!s.command||s.outcomeUnknown;
 const expired=s.turnRemainingSeconds===0||s.abilityRemainingSeconds===0;
 const lines=pickLines(s.view,a,sel);
 const alert=s.error||s.outcomeUnknown?'<p class="modal-alert" role="alert">'+esc(s.error||'操作结果未知，请重试原请求。')+'</p>':'';
 return '<div class="veil" data-real-game-pick><section class="modal pick-modal" role="dialog" aria-modal="true" aria-labelledby="pick-title" tabindex="-1">'+
  '<h2 id="pick-title">'+esc(abilityName(a.ability_type))+' 确认目标</h2>'+
  '<ul class="pick-list">'+lines.map(l=>'<li>'+esc(l)+'</li>').join('')+'</ul>'+
  '<p class="modal-note">确认前牌桌保持背面；确认后只向你展示。</p>'+alert+
  '<div class="button-row"><button type="button" class="outline" data-action="realGameResetPick" data-modal-cancel>重新选择</button>'+
  button(pickLabel(a.ability_type),'realGameConfirmAbility','primary',locked||expired)+'</div>'+
  '</section></div>';
}
function placementOverlay(s){
 const c=s.context;
 if(!c||c.decision_type!=='HandleReplacePlacement')return '';
 const p=c.replace_placement;
 const locked=!!s.command||s.outcomeUnknown,turnExpired=s.turnRemainingSeconds===0;
 const disabled=locked||turnExpired;
 let title='完成替换放置',body='',actions='';
 if(p.task==='ChooseNewCardPosition'){
  title='这张牌放回哪里？';
  body='<p class="modal-note">选择这张牌在自己手牌中的位置。</p>';
  actions=p.candidate_positions.map(n=>button('放在第 '+(n+1)+' 张','realGamePlacementPosition:'+n,'outline',disabled)).join('');
 }else if(p.task==='ChooseMainCardSide'){
  title='主牌放哪一侧？';
  body='<p class="modal-note">主牌指刚拿到的那张牌。</p>';
  actions=button('主牌放左侧','realGamePlacementSide:Left','outline',disabled)+
   button('主牌放右侧','realGamePlacementSide:Right','outline',disabled);
 }else{
  title='罚牌放哪一侧？';
  body='<p class="modal-note">主牌方向已记录为 '+(p.main_card_side==='Left'?'左侧':'右侧')+'。</p>';
  actions=button('罚牌放左侧','realGamePlacementSide:Left','outline',disabled)+
   button('罚牌放右侧','realGamePlacementSide:Right','outline',disabled);
 }
 const alert=s.error||s.outcomeUnknown?'<p class="modal-alert" role="alert">'+esc(s.error||'操作结果未知，请重试原请求。')+'</p>':'';
 return '<div class="veil" data-real-game-placement><section class="modal placement-modal" role="dialog" aria-modal="true" aria-labelledby="placement-title" tabindex="-1">'+
  '<h2 id="placement-title">'+esc(title)+'</h2>'+body+alert+
  '<div class="button-row"><button type="button" class="quiet" data-action="realGameClosePlacement" data-modal-cancel>稍后决定</button>'+actions+'</div>'+
  '</section></div>';
}
function tableStatus(s,g,me,{initial,settling,active,turnExpired}){
 const c=s.context;
 const mine=g.active_turn?.acting_account_id===me.account_id;
 const lines=[];
 const add=(cls,text,actions='')=>lines.push('<div class="notice-line '+cls+'" role="'+(cls==='notice-error'?'alert':'status')+'">'+
  text+(actions?'<span class="notice-actions">'+actions+'</span>':'')+'</div>');
 if(settling)add('notice-info','轮次结算中：本轮已结束，等待服务器完成结算…');
 else if(!initial&&mine){
  if(!c)add('notice-info','正在从服务器获取你的合法操作。',button('同步状态','realGameRefresh','outline'));
  else if(!['ChooseAction','HandleMainCard','HandleReplacePlacement','ChooseAbilityTarget','ObserveAbilityReveal'].includes(c.decision_type))
   add('notice-info','当前决策类型尚未支持，请同步权威视图。',button('同步状态','realGameRefresh','outline'));
 }
 if(turnExpired&&(initial||mine))add('notice-info','回合计时已到，等待服务器迁移。');
 if(s.outcomeUnknown)add('notice-error',esc(s.error||'操作结果未知，请重试原请求。'),button('重试原请求','realGameRetry','gold'));
 else if(s.error)add('notice-error',esc(s.error));
 if(!lines.length)return '';
 return '<div class="table-status">'+lines.join('')+'</div>';
}
function intermissionMarkup(s,g,me){
 const players=[...g.players].sort((a,b)=>a.seat_index-b.seat_index);
 const readyCount=players.filter(p=>p.next_round_ready).length;
 const pending=players.filter(p=>!p.next_round_ready&&p.account_id!==me.account_id).map(p=>p.username);
 const clock='<div class="intermission-clock"><span class="timer" data-real-game-ready-timer role="timer">⏱ '+
  esc(timeText(s.readyRemainingSeconds||0))+'</span><small>已返回 '+readyCount+' / '+players.length+'</small></div>';
 if(me.next_round_ready)
  return '<div class="table-zone intermission-zone"><div class="intermission-wait" role="status">'+
   '<p class="intermission-lead">已返回牌桌，等待其他玩家…</p>'+clock+
   (pending.length?'<p class="intermission-pending">等待：'+esc(pending.join('、'))+'</p>':'')+
   '<p class="intermission-hint">全部玩家返回后立即开始，倒计时结束也会开始。</p></div></div>';
 // The only way in unconfirmed is a reload before the settlement loaded or a
 // failed confirmation; both recover through the settlement, never a new step.
 return '<div class="table-zone intermission-zone"><div class="intermission-wait" role="status">'+
  '<p class="intermission-lead">尚未确认返回牌桌</p>'+clock+
  '<p class="intermission-hint">打开「更多 → 查看结果」，点「返回牌桌」即可确认；全部确认或倒计时结束后自动开始。</p></div></div>';
}
function resultPlayers(result){
 return [...result.players].sort((a,b)=>a.seat_index-b.seat_index);
}
function resultWinners(result){
 const names=result.winner_account_ids.map(id=>result.players.find(p=>p.account_id===id)?.username).filter(Boolean);
 return names;
}
function winnerTag(result,accountId){
 return result.state==='Completed'&&result.winner_account_ids.includes(accountId)?
  '<span class="score-tag winner-tag">赢家</span>':'';
}
function scoreTags(p,scoreResetUsed){
 const tags=[];
 if(p.extra_penalty_points>0)tags.push('额外罚分 +'+p.extra_penalty_points);
 if(p.is_cabo_caller)tags.push(p.cabo_success===true?'CABO 成功':p.cabo_success===false?'CABO 失败':'CABO 已记录');
 if(p.is_kamikaze)tags.push('Kamikaze');
 if(p.reset_applied)tags.push('已重置');
 if(scoreResetUsed&&!p.reset_applied)tags.push('分数重置已使用');
 return tags.map(t=>'<span class="score-tag">'+esc(t)+'</span>').join('');
}
function totalsMarkup(result){
 return '<section class="result-panel"><span class="eyebrow">累计进度</span><h2>玩家总分</h2><ul class="score-list">'+
  resultPlayers(result).map(p=>'<li class="score-row"><div class="score-line"><strong class="score-name">'+esc(p.username)+'</strong>'+winnerTag(result,p.account_id)+
   '<span class="score-chip">累计 <b>'+esc(p.game_total)+'</b></span>'+
   (p.score_reset_used?'<span class="score-tag">分数重置已使用</span>':'')+'</div></li>').join('')+'</ul></section>';
}
function roundResultMarkup(result,latest){
 const names=new Map(result.players.map(p=>[p.account_id,p.username]));
 const resetUsed=new Map(result.players.map(p=>[p.account_id,p.score_reset_used]));
 const rows=[...latest.players].sort((a,b)=>a.seat_index-b.seat_index).map(p=>{
  const cards=[...p.final_hand_cards].sort((a,b)=>a.position-b.position)
   .map(c=>'<span class="result-card-value">'+esc(c.position+1)+': '+esc(c.value)+'</span>').join(' ');
  const tags=scoreTags(p,resetUsed.get(p.account_id));
  return '<li class="score-row"><div class="score-line"><strong class="score-name">'+esc(p.username)+'</strong>'+winnerTag(result,p.account_id)+
   '<span class="score-chip">本轮得分 <b>'+esc(p.round_score)+'</b></span>'+
   '<span class="score-chip">累计 <b>'+esc(p.game_total_after)+'</b></span></div>'+
   '<div class="score-meta"><span class="score-cards">手牌 '+cards+'</span><span>手牌和 '+esc(p.hand_sum)+'</span>'+
   (tags?'<span class="score-tags">'+tags+'</span>':'')+'</div></li>';
 }).join('');
 return '<section class="result-panel"><div class="result-panel-head"><div><span class="eyebrow">最近完成的轮次</span><h2>第 '+esc(latest.round_number)+' 轮结算</h2></div>'+
  '<span class="gold-chip">CABO：'+(latest.cabo_caller_account_id?esc(names.get(latest.cabo_caller_account_id)||'玩家'):'—')+'</span></div>'+
  '<ul class="score-list">'+rows+'</ul></section>';
}
function previousRoundsMarkup(result){
 if(!result.previous_rounds.length)return '';
 const names=new Map(result.players.map(p=>[p.account_id,p.username]));
 const rows=result.previous_rounds.map(r=>{
  const scores=[...r.players].sort((a,b)=>a.seat_index-b.seat_index)
   .map(p=>'<span>'+esc(names.get(p.account_id)||'玩家')+' <b>'+esc(p.round_score)+'</b></span>').join('');
  return '<div class="previous-round"><strong>第 '+esc(r.round_number)+' 轮</strong><small>CABO：'+
   (r.cabo_caller_account_id?esc(names.get(r.cabo_caller_account_id)||'玩家'):'—')+'</small><div>'+scores+'</div></div>';
 }).join('');
 return '<details class="result-panel result-history"><summary><span class="eyebrow">更早完成</span><strong>历史轮次</strong><small>共 '+esc(result.previous_rounds.length)+' 轮</small></summary>'+
  '<div class="previous-rounds">'+rows+'</div></details>';
}
function resultMarkup(s){
 const roundPopup=!!s.roundPopup&&s.result?.state==='Playing';
 const toolbar='<div class="real-table-toolbar">'+
  button('刷新结果','realGameRefreshResult','small quiet')+
  (s.terminal?button('返回房间','realGameBackToRoom','small quiet'):'')+
  (s.view&&!s.terminal?button(roundPopup?'返回牌桌':'返回对局','realGameCloseResult','small quiet'):'')+
  button('返回账号','realGameBack','small quiet')+'</div>';
 const header='<div class="game-header"><div><span class="eyebrow">对局结算</span><h1>'+
  (s.result?.state==='Completed'?'对局结束':s.result?.state==='Aborted'?'对局已中止':roundPopup?'轮次结算':'对局结果')+'</h1></div>'+toolbar+'</div>';
 if(!s.result&&s.resultLoading)return '<div class="game-shell real-table">'+header+statePanel({eyebrow:'GAME RESULT',title:'正在读取结算',busy:true,
  body:'<p role="status">正在从服务器获取对局结果…</p><p class="hint">读取失败不会改变服务器上的对局结果。</p>',
  actions:button('返回账号','realGameBack','quiet')})+'</div>';
 if(!s.result)return '<div class="game-shell real-table">'+header+statePanel({tone:'error',eyebrow:'GAME RESULT',title:'无法读取结算',
  error:s.resultError||s.error||'结果暂不可用。',
  body:'<p class="hint">重试只重新读取服务器结果，不会修改对局。</p>',
  actions:button('重试读取结果','realGameRefreshResult','primary')+button('返回房间','realGameBackToRoom','outline')+button('返回账号','realGameBack','quiet')})+'</div>';
 const r=s.result,winners=resultWinners(r);
 let banner;
 if(r.state==='Completed')banner='<section class="result-banner"><div class="banner-copy"><span class="eyebrow">WINNER</span><h2>'+esc(winners.length?winners.join('、'):'服务器未返回赢家')+'</h2><p>对局已完成，以下为服务器返回的最终结算。</p></div></section>';
 else if(r.state==='Aborted')banner='<section class="result-banner"><div class="banner-copy"><span class="eyebrow">ABORTED</span><h2>本局无赢家</h2><p>对局已被房主中止。'+(r.latest_completed_round?'以下为已完成轮次的历史结算。':'')+'</p></div></section>';
 else if(roundPopup)banner='<section class="result-banner round-banner"><div class="banner-copy"><span class="eyebrow">ROUND COMPLETE</span><h2>第 '+esc(r.latest_completed_round?.round_number??'—')+' 轮结束</h2><p>本轮得分已结算。返回牌桌确认进入下一轮；全部玩家确认或倒计时结束后，第 '+esc(r.active_round_number??'—')+' 轮开始。</p></div>'+
  '<button type="button" class="primary" data-action="realGameCloseResult">返回牌桌</button></section>';
 else banner='<section class="result-banner"><div class="banner-copy"><span class="eyebrow">IN PROGRESS</span><h2>对局仍在进行</h2><p>当前第 '+esc(r.active_round_number??'—')+' 轮尚未结束；以下为已完成轮次与当前累计，不代表最终胜负。</p></div></section>';
 const scores=r.latest_completed_round?roundResultMarkup(r,r.latest_completed_round):totalsMarkup(r);
 const error=s.resultError?'<p class="real-table-error" role="alert">'+esc(s.resultError)+'</p>':'';
 return '<div class="game-shell real-table result-shell">'+header+error+
  banner+scores+previousRoundsMarkup(r)+'</div>';
}
export function realGameMarkup(s,ui={}){
 if(s.showResult||s.terminal)return resultMarkup(s);
 const g=s.view;
 const toolbar='<div class="real-table-toolbar">'+button('同步状态','realGameRefresh','small quiet')+
  (g?button('查看结果','realGameResult','small quiet'):'')+button('返回账号','realGameBack','small quiet')+'</div>';
 if(!g)return '<div class="game-shell real-table"><div class="game-header"><div><span class="eyebrow">对局</span><h1>CABO 对局</h1></div>'+toolbar+'</div>'+
  statePanel({tone:s.error?'error':'info',eyebrow:'GAME VIEW',title:s.error?'暂时无法读取对局':'正在验证游戏访问资格',
   error:s.error,busy:!s.error&&s.loading,
   body:s.error?'<p class="hint">读取失败不会改变服务器上的对局状态；可以重试或返回账号。</p>'
    :'<p role="status">正在从服务器读取权威 GameView…</p><p class="hint">页面只展示服务器返回的视图。</p>',
   actions:button('重试读取','realGameRefresh','primary')+button('返回账号','realGameBack','quiet')})+'</div>';
 const me=g.players.find(p=>p.account_id===g.viewer_account_id);
 if(!me)return '<div class="game-shell real-table"><div class="game-header"><div><span class="eyebrow">对局</span><h1>CABO 对局</h1></div>'+toolbar+'</div>'+
  statePanel({tone:'error',eyebrow:'GAME VIEW',title:'无法确认当前玩家',
   error:'服务器返回的玩家列表不包含当前登录账号。',
   body:'<p class="hint">可以重新同步；如果持续出现，请返回账号核对登录身份。</p>',
   actions:button('重新同步','realGameRefresh','primary')+button('返回账号','realGameBack','quiet')})+'</div>';
 const initial=g.phase==='InitialPeek',settling=g.phase==='Settling',finalTurns=g.phase==='FinalTurns',intermission=g.phase==='RoundIntermission';
 const active=initial&&s.peekAllowed;
 const confirmed=new Set(initial?[...me.initial_peek_confirmed_positions,...s.acceptedPositions]:[]);
 const count=confirmed.size;
 const acting=g.active_turn?.acting_account_id;
 const locked=!!s.command||s.outcomeUnknown;
 const turnExpired=s.turnRemainingSeconds===0;
 // Relative seat order: keep the viewer at the bottom and preserve clockwise order.
 const others=[...g.players].filter(p=>p.account_id!==me.account_id)
  .sort((a,b)=>((a.seat_index-me.seat_index+4)%4)-((b.seat_index-me.seat_index+4)%4));
 const positions=others.length===1?[0]:others.length===2?[2,1]:[2,0,1];
 const cards=(p,own)=>[...p.hand_cards].sort((a,b)=>a.position-b.position)
  .map(c=>cardMarkup(c,{own,ownerId:p.account_id,s,g,me,initialActive:active,confirmed:own?confirmed:new Set(),initialCount:count,settling})).join('');
 const mark=p=>{
  let value=initial?(p.initial_peek_completed?'<span class="turn-mark">已结束</span>':''):
   acting===p.account_id?'<span class="turn-mark">'+(p.account_id===me.account_id?'你的回合':'行动中')+'</span>':'';
  return value+publicAbilityMark(g,p);
 };
 // Always rendered with a reserved digit slot, so a late or changing total
 // never reflows the name row.
 const scoreChip=accountId=>{
  const row=(s.scores||[]).find(x=>x.account_id===accountId);
  const total=row?row.game_total:null;
  return '<span class="seat-score" title="'+(Number.isInteger(total)?'本局累计 '+esc(total)+' 分':'正在读取本局累计分数')+'">累计 <b>'+
   (Number.isInteger(total)?esc(total):'—')+'</b></span>';
 };
 const opponents=others.map((p,i)=>'<div class="opponent pos-'+positions[i]+'"><div class="opponent-name"><span class="player-bubble">'+esc(p.username[0]||'?')+'</span><strong>'+esc(p.username)+'</strong>'+mark(p)+scoreChip(p.account_id)+'</div><div class="mini-hand">'+cards(p,false)+'</div><small>'+p.hand_cards.length+' 张牌</small></div>').join('');
 const stripMarkup=seatStrip(s,g,me,{initial,active,turnExpired,confirmed});
 const statusLine=tableStatus(s,g,me,{initial,settling,active,turnExpired});
 const canCallCabo=!!s.context&&s.context.decision_type==='ChooseAction'&&
  s.context.legal_actions.includes('CallCabo')&&acting===me.account_id;
 const caboReady=canCallCabo&&g.phase==='PlayerTurn'&&!locked&&!turnExpired;
 // One stable slot for every felt phase: after the call it stays a disabled
 // button, so the header keeps its height. The phase notice is a separate
 // floating banner anchored to the table edge, outside the document flow.
 const caboHint=caboReady?'呼叫 CABO，进入最后行动':
  finalTurns?'呼叫 CABO，最后行动阶段已开始，不能再次呼叫':
  '呼叫 CABO，轮到你行动且尚未抽牌时可用';
 const caboButton=!intermission?
  '<button type="button" class="'+(caboReady?'gold':'quiet')+' small cabo-action" data-action="realGameCallCabo"'+
  ' aria-label="'+caboHint+'"'+(caboReady?'':' disabled')+' title="'+caboHint+'">呼叫 CABO</button>':'';
 const finalTurnBanner=finalTurns?
  '<div class="final-turn-banner" role="status">最后行动阶段 · CABO 呼叫者：'+
  esc(g.cabo_caller_account_id?playerName(g,g.cabo_caller_account_id):'待确认')+
  ' · 剩余最后行动：'+(g.final_turns_remaining_account_ids.length?esc(g.final_turns_remaining_account_ids.map(id=>playerName(g,id)).join('、')):'无')+'</div>':'';
 const connWarning=!s.wsConnected?'<span class="conn-warning" role="status">● 未连接</span>':'';
 const gameDisband=ui.isHost===true?'<button type="button" class="menu-item danger" data-action="realGameDisband">解散房间</button>':'';
 const gameMenu='<details class="game-menu"><summary aria-label="更多游戏操作" title="更多游戏操作">更多</summary><div class="game-menu-panel">'+
  '<span class="menu-connection '+(s.wsConnected?'connected':'disconnected')+'">● '+(s.wsConnected?'实时连接正常':'实时连接已断开')+'</span>'+
  '<button type="button" class="menu-item" data-action="realGameRefresh">同步状态</button>'+
  '<button type="button" class="menu-item" data-action="realGameResult">查看结果</button>'+
  gameDisband+
  '<button type="button" class="menu-item" data-action="realGameBack">返回账号</button>'+
  '</div></details>';
 const timer=intermission?timeText(s.readyRemainingSeconds):initial?timeText(s.remainingSeconds):s.turnRemainingSeconds!=null?timeText(s.turnRemainingSeconds):'—';
 const discardValue=g.discard_pile.top_card_value;
 const discardAbility=cardAbility(discardValue);
 const discardLabel='弃牌堆顶牌'+(discardValue!=null?'：'+discardValue+(discardAbility?'，'+discardAbility.name+'（'+discardAbility.label+'）':''):'为空')+(canTake(s,g,me)?'，可取牌':'');
 return '<div class="game-shell real-table"><div class="game-header"><div><span class="eyebrow">'+(g.active_turn?'回合 '+esc(g.active_turn.turn_number):'对局')+'</span><h1>'+(intermission?'轮次间等待':initial?'初始查看手牌':settling?'轮次结算':finalTurns?'最后行动':'回合进行中')+'</h1></div><div class="game-meta"><span class="phase-chip">'+esc(phaseLabel(g.phase))+'</span><span class="timer" data-real-game-timer role="timer" aria-live="off">⏱ '+esc(timer)+'</span>'+caboButton+connWarning+gameMenu+'</div></div>'+
  statusLine+(intermission?intermissionMarkup(s,g,me):'<div class="table-zone">'+finalTurnBanner+swapNoticeMarkup(g,me,s.swapNotice)+'<div class="game-felt"><div class="felt-outline"></div><span class="felt-pip pip-a" aria-hidden="true">♤</span><span class="felt-pip pip-b" aria-hidden="true">♧</span>'+'<div class="top-players">'+opponents+'</div>'+
  '<div class="piles"><div class="pile-slot"><button type="button" class="deck'+(canDraw(s,g,me)?' interactive':'')+'" '+(canDraw(s,g,me)?'data-action="realGameDraw"':'disabled')+' aria-label="抽牌堆，'+(canDraw(s,g,me)?'可抽牌：':'')+esc(g.draw_pile.card_count)+' 张"><span>CABO</span></button><span>抽牌堆 · '+esc(g.draw_pile.card_count)+'</span></div>'+
  '<div class="pile-slot"><button type="button" class="deck discarded'+(canTake(s,g,me)?' interactive':'')+'" '+(canTake(s,g,me)?'data-action="realGameTakeDiscard"':'disabled')+' aria-label="'+esc(discardLabel)+'"'+(discardAbility?' title="'+esc(discardAbility.name+'：'+discardAbility.effect)+'"':'')+'><span>'+esc(discardValue??'—')+'</span>'+(discardAbility?'<span class="discard-ability" aria-hidden="true">'+esc(discardAbility.name)+'</span>':'')+'</button><span>弃牌堆 · '+esc(g.discard_pile.card_count)+'</span></div></div>'+
  '<div class="self-seat">'+stripMarkup+'<div class="self-name"><span class="player-bubble">你</span><strong>'+esc(me.username)+'</strong>'+mark(me)+scoreChip(me.account_id)+'</div><div class="self-hand" style="--hand-count:'+me.hand_cards.length+'">'+cards(me,true)+'</div><small>'+me.hand_cards.length+' 张牌</small></div></div></div>')+
  (ui.showDrawnCard===false?'':drawnCardOverlay(s))+(ui.showReveal===false?'':revealOverlay(s))+
  (ui.showPick===false?'':confirmAbilityOverlay(s))+(ui.showPlacement===false?'':placementOverlay(s))+'</div>';
}
function canDraw(s,g,me){
 const c=s.context;
 return !!c&&c.decision_type==='ChooseAction'&&g.active_turn?.acting_account_id===me.account_id&&
  c.legal_actions.includes('DrawFromDrawPile')&&!s.command&&!s.outcomeUnknown&&s.turnRemainingSeconds!==0;
}
function canTake(s,g,me){
 const c=s.context;
 return !!c&&c.decision_type==='ChooseAction'&&g.active_turn?.acting_account_id===me.account_id&&
  c.legal_actions.includes('TakeFromDiscardPile')&&!s.command&&!s.outcomeUnknown&&s.turnRemainingSeconds!==0;
}
