/** Real GameView renderer using the existing Mock table's visual vocabulary.
 * Private values are read only from the authorized ephemeral overlay.
 * No Mock state, actions, round number or game rules are imported here.
 */
import {cardAbility,abilityLegendMarkup} from './card-abilities.js';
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
const phaseLabel=phase=>({InitialPeek:'初始查看',PlayerTurn:'玩家回合',FinalTurns:'最后行动',Settling:'轮次结算'}[phase]||phase);
const abilityName=type=>({Peek:'Peek',Spy:'Spy',Swap:'Swap'}[type]||type);
function abilityBadge(ability,accessible=false){
 return '<span class="card-ability"'+(accessible?'':' aria-hidden="true"')+'><b>'+esc(ability.name)+'</b><small>'+esc(ability.label)+'</small></span>';
}
function secretCard(value,label,ability=null){
 return '<div class="secret-card" role="status" aria-live="polite"><span class="secret-label">'+esc(label)+' · 仅你可见</span><strong class="secret-value">'+esc(value)+'</strong>'+
  (ability?'<span class="secret-ability"><b>'+esc(ability.name)+'</b> '+esc(ability.label)+' · '+esc(ability.effect)+'</span>':'')+'</div>';
}
function matches(list,ownerId,position){
 return Array.isArray(list)&&list.some(t=>t.owner_account_id===ownerId&&t.position===position);
}
function playerName(g,id){
 return g.players.find(p=>p.account_id===id)?.username||'玩家';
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
 const publicTitle=publicFace&&ability?' title="'+esc(ability.name+'：'+ability.effect)+'"':'';
 const aria=privateFace?'':' aria-label="第 '+(card.position+1)+' 张牌，'+description+'"';
 return '<button type="button" class="playing-card '+(face?'face-up':'face-down')+(privateFace?' private-face':'')+
  (ability?' has-ability':'')+(selectable?' selectable':'')+(selected?' selected':'')+
  (own&&confirmed.has(card.position)?' peek-confirmed':'')+(publicTarget?' public-ability-target':'')+
  '" '+(selectable?'data-action="'+esc(action)+'" aria-pressed="'+(selected?'true':'false')+'"':'disabled')+
  aria+publicTitle+'>'+
  (privateFace?'<span class="sr-only">第 '+(card.position+1)+' 张牌，私人查看：</span>':'')+
  '<span class="card-corner" aria-hidden="true">'+(face?esc(value):'✦')+'</span><span class="card-center">'+(face?esc(value):'CABO')+
  '</span>'+(ability?abilityBadge(ability,privateFace):'<span class="card-corner bottom" aria-hidden="true">'+(face?esc(value):'✦')+'</span>')+'</button>';
}
function targetButton(label,action,selected,disabled){
 return button(label,action,'outline choice-button'+(selected?' choice-selected':''),disabled,selected);
}
function candidateList(g,items,kind,selected,disabled){
 if(!items.length)return '<p class="hint">当前没有可用的'+kind+'目标。</p>';
 return '<div class="target-list">'+items.map(t=>{
  const selectedHere=kind==='Peek'?selected?.type==='Peek'&&selected.position===t.position:
   kind==='Spy'?selected?.type==='Spy'&&selected.ownerAccountId===t.owner_account_id&&selected.position===t.position:
   kind==='SwapOwn'?selected?.type==='Swap'&&selected.ownPosition===t.position:
   selected?.type==='Swap'&&selected.otherOwnerAccountId===t.owner_account_id&&selected.otherPosition===t.position;
  const action=kind==='Peek'?'realAbilityPeek:'+t.position:
   kind==='Spy'?'realAbilitySpy:'+t.owner_account_id+':'+t.position:
   kind==='SwapOwn'?'realAbilitySwapOwn:'+t.position:
   'realAbilitySwapOther:'+t.owner_account_id+':'+t.position;
  const owner=kind==='Peek'||kind==='SwapOwn'?'你':playerName(g,t.owner_account_id);
  return targetButton(owner+' · 第 '+(t.position+1)+' 张',action,selectedHere,disabled);
 }).join('')+'</div>';
}
function abilityActions(s,c,a){
 const locked=!!s.command||s.outcomeUnknown;
 const expired=s.turnRemainingSeconds===0||s.abilityRemainingSeconds===0;
 const sel=s.abilitySelection;
 const complete=a.ability_type==='Peek'?sel?.type==='Peek':
  a.ability_type==='Spy'?sel?.type==='Spy':
  !!(sel?.type==='Swap'&&Number.isInteger(sel.ownPosition)&&sel.otherOwnerAccountId&&Number.isInteger(sel.otherPosition));
 const confirmLabel=a.ability_type==='Peek'?'确认查看自己这张':a.ability_type==='Spy'?'确认查看对方这张':'确认交换这两张';
 let actions=button(confirmLabel,'realGameConfirmAbility','primary',!complete||locked||expired);
 actions+=button('结束能力','realGameEndAbility','outline',locked||expired);
 if(c.legal_actions.includes('UndoAbilityDiscard'))
  actions+=button('撤销本次能力弃牌','realGameUndoAbility','quiet',locked||expired);
 return actions;
}
function actionPanel(s,g,me,{initial,settling,acting,active,confirmed}){
 const c=s.context,locked=!!s.command||s.outcomeUnknown;
 const turnExpired=s.turnRemainingSeconds===0;
 if(initial){
  if(me.initial_peek_completed)return {title:'等待其他玩家',description:'你已结束初始查看，等待其他玩家或共享截止时间。',actions:''};
  if(s.command?.kind==='end')return {title:'正在确认结束查看',description:'等待服务器确认，私人牌值已隐藏。',actions:''};
  if(!active)return {title:'等待服务器同步',description:'查看窗口已结束或暂不可用，阶段以服务器为准。',actions:''};
  return {title:'选择最多两张不同的初始牌',description:'已查看 '+confirmed.size+' / 2 · 剩余 '+Math.max(0,2-confirmed.size)+' 次 · 共享 45 秒；查看两张不自动结束。',
   actions:button('结束初始查看','realGameEnd','primary',locked||turnExpired)};
 }
 if(settling)return {title:'轮次结算中',description:'本轮已结束，等待服务器完成结算；结算完成后可查看结果。',actions:''};
 if(acting!==me.account_id){
  const target=g.active_ability?playerName(g,g.active_ability.target_owner_account_id)+' 的第 '+(g.active_ability.target_position+1)+' 张牌':'';
  return {title:'等待其他玩家行动',description:'当前行动玩家：'+playerName(g,acting)+
   (g.active_ability?' · 公开能力 '+abilityName(g.active_ability.ability_type)+' 正在查看 '+target:'')+'.',actions:''};
 }
 if(!c)return {title:'正在读取行动选项',description:s.error||'正在从服务器获取你的合法操作。',actions:button('同步状态','realGameRefresh','primary')};
 const expiredNote=turnExpired?' · 回合计时已到，等待服务器迁移。':'';
 if(c.decision_type==='ChooseAction'){
  let actions='';
  if(c.legal_actions.includes('DrawFromDrawPile'))actions+=button('从抽牌堆抽牌','realGameDraw','primary',locked||turnExpired);
  if(c.legal_actions.includes('TakeFromDiscardPile'))actions+=button('取弃牌堆顶牌','realGameTakeDiscard','outline',locked||turnExpired);
  if(c.legal_actions.includes('CallCabo'))actions+=button('呼叫 CABO','realGameCallCabo','gold',locked||turnExpired);
  return {title:'选择行动',description:'抽牌堆 '+g.draw_pile.card_count+' 张 · 弃牌堆顶牌 '+(g.discard_pile.top_card_value??'—')+
   ' · 呼叫 CABO 后进入最后行动。'+expiredNote,actions};
 }
 if(c.decision_type==='HandleMainCard'){
  const fromDraw=c.main_card?.source==='DrawPile';
  let actions='',privateMarkup='';
  if(fromDraw){
   if(Number.isInteger(s.currentActionValue))privateMarkup=secretCard(s.currentActionValue,'当前抽到的牌',cardAbility(s.currentActionValue));
   else if(locked)privateMarkup='<p class="hint">操作已提交，私人牌值已隐藏。</p>';
   else privateMarkup='<p class="hint">正在读取抽到的牌…</p>';
  }else{
   privateMarkup='<div class="main-card-public"><span>弃牌堆顶牌（公开）</span><strong>'+esc(c.main_card.value)+'</strong>'+
    (cardAbility(c.main_card.value)?'<small>'+esc(cardAbility(c.main_card.value).name)+' · '+esc(cardAbility(c.main_card.value).effect)+'</small>':'')+'</div>';
  }
  if(fromDraw&&c.legal_actions.includes('DiscardDrawPileCard'))
   actions+=button('弃掉抽到的牌','realGameDiscardDrawn','primary',locked||turnExpired);
  if(c.legal_actions.includes('UsePeek'))actions+=button('用 Peek 查看自己一张','realGameUseAbility:Peek','gold',locked||turnExpired);
  if(c.legal_actions.includes('UseSpy'))actions+=button('用 Spy 查看对手一张','realGameUseAbility:Spy','gold',locked||turnExpired);
  if(c.legal_actions.includes('UseSwap'))actions+=button('用 Swap 交换两张','realGameUseAbility:Swap','gold',locked||turnExpired);
  const count=s.replaceSelection.length;
  if(c.legal_actions.includes('SingleCardReplace'))
   actions+=button('替换选中的 1 张','realGameReplaceSelected','outline',count!==1||locked||turnExpired);
  if(c.legal_actions.includes('MultiCardReplace'))
   actions+=button('替换选中的多张','realGameReplaceSelected','outline',count<2||count>4||locked||turnExpired);
  if(count)actions+=button('清除选择','realGameClearSelection','quiet',locked);
  return {title:'处理刚拿到的牌',description:(fromDraw?'这张牌来自抽牌堆，只有你能看到牌值。':'这张牌来自弃牌堆，牌值公开。')+
   ' 点击自己的手牌选择替换目标；当前已选 '+count+' 张。'+expiredNote,actions,privateMarkup};
 }
 if(c.decision_type==='HandleReplacePlacement'){
  const p=c.replace_placement;
  let actions='';
  if(p.task==='ChooseNewCardPosition'){
   actions=p.candidate_positions.map(n=>button('放在位置 '+(n+1),'realGamePlacementPosition:'+n,'outline',locked||turnExpired)).join('');
  }else if(p.task==='ChooseMainCardSide'){
   actions=button('主牌放左侧','realGamePlacementSide:Left','outline',locked||turnExpired)+
    button('主牌放右侧','realGamePlacementSide:Right','outline',locked||turnExpired);
  }else{
   actions=button('罚牌放左侧','realGamePlacementSide:Left','outline',locked||turnExpired)+
    button('罚牌放右侧','realGamePlacementSide:Right','outline',locked||turnExpired);
  }
  const description=p.task==='ChooseNewCardPosition'?'按服务器要求，为这张牌选择放回的位置。':
   p.task==='ChooseMainCardSide'?'按服务器要求选择主牌的放置方向。':
   '主牌方向已记录为 '+(p.main_card_side==='Left'?'左侧':'右侧')+'；请选择罚牌的放置方向。';
  return {title:'完成替换放置',description:description+expiredNote,actions};
 }
 if(c.decision_type==='ChooseAbilityTarget'){
  const a=c.ability_targets;
  let lists='';
  if(a.ability_type==='Peek')lists='<div class="target-group"><h3>你的背面牌</h3>'+candidateList(g,a.peek_candidates,'Peek',s.abilitySelection,locked||turnExpired||s.abilityRemainingSeconds===0)+'</div>';
  else if(a.ability_type==='Spy')lists='<div class="target-group"><h3>对手的背面牌</h3>'+candidateList(g,a.spy_candidates,'Spy',s.abilitySelection,locked||turnExpired||s.abilityRemainingSeconds===0)+'</div>';
  else lists='<div class="target-group"><h3>你的牌</h3>'+candidateList(g,a.swap_own_candidates,'SwapOwn',s.abilitySelection,locked||turnExpired||s.abilityRemainingSeconds===0)+
   '</div><div class="target-group"><h3>对方的牌</h3>'+candidateList(g,a.swap_other_candidates,'SwapOther',s.abilitySelection,locked||turnExpired||s.abilityRemainingSeconds===0)+'</div>';
  return {title:abilityName(a.ability_type)+' 选择目标',description:'目标只用于本次能力；未确认前牌面保持背面。'+
   (s.abilityRemainingSeconds!=null?' 能力剩余 '+timeText(s.abilityRemainingSeconds)+'。':''),
   actions:abilityActions(s,c,a),extra:lists};
 }
 if(c.decision_type==='ObserveAbilityReveal'){
  const r=c.ability_reveal;
  const owner=playerName(g,r.target_owner_account_id);
  const privateMarkup=s.abilityReveal?secretCard(s.abilityReveal.value,r.ability_type+' 查看结果 · '+owner+' 第 '+(r.target_position+1)+' 张',cardAbility(s.abilityReveal.value)):
   '<p class="hint" role="status">正在读取私人查看结果，或授权已结束。</p>';
  return {title:r.ability_type+' 查看结果',description:'只有你能看到这个牌值；结束能力前不会翻面。'+
   (s.abilityRemainingSeconds!=null?' 剩余 '+timeText(s.abilityRemainingSeconds)+'。':''),
   actions:button('结束能力','realGameEndAbility','primary',locked||turnExpired||s.abilityRemainingSeconds===0),
   privateMarkup};
 }
 return {title:'等待服务器同步',description:'当前决策类型尚未支持，请同步权威视图。',actions:button('同步状态','realGameRefresh','primary')};
}
function resultPlayers(result){
 return [...result.players].sort((a,b)=>a.seat_index-b.seat_index);
}
function resultWinners(result){
 const names=result.winner_account_ids.map(id=>result.players.find(p=>p.account_id===id)?.username).filter(Boolean);
 return names;
}
function roundResultMarkup(result,latest){
 const names=new Map(result.players.map(p=>[p.account_id,p.username]));
 const rows=[...latest.players].sort((a,b)=>a.seat_index-b.seat_index).map(p=>{
  const cards=[...p.final_hand_cards].sort((a,b)=>a.position-b.position)
   .map(c=>'<span class="result-card-value">'+esc(c.position+1)+': '+esc(c.value)+'</span>').join(' ');
  const cabo=p.is_cabo_caller?(p.cabo_success===true?'成功':p.cabo_success===false?'失败':'已记录'):'—';
  return '<tr><th scope="row">'+esc(p.username)+'</th><td>'+cards+'</td><td>'+esc(p.hand_sum)+'</td><td>'+esc(p.round_score)+
   '</td><td>'+esc(p.extra_penalty_points)+'</td><td>'+cabo+'</td><td>'+(p.is_kamikaze?'是':'—')+'</td><td>'+(p.reset_applied?'已重置':'—')+
   '</td><td>'+esc(p.game_total_after)+'</td></tr>';
 }).join('');
 return '<section class="result-panel"><div class="result-panel-head"><div><span class="eyebrow">最近完成的轮次</span><h2>第 '+esc(latest.round_number)+' 轮结算</h2></div>'+
  '<span class="gold-chip">CABO：'+(latest.cabo_caller_account_id?esc(names.get(latest.cabo_caller_account_id)||'玩家'):'—')+'</span></div>'+
  '<div class="result-table-wrap"><table class="result-table"><thead><tr><th scope="col">玩家</th><th scope="col">最终手牌</th><th scope="col">手牌和</th><th scope="col">本轮得分</th><th scope="col">额外罚分</th><th scope="col">CABO</th><th scope="col">Kamikaze</th><th scope="col">重置</th><th scope="col">累计</th></tr></thead><tbody>'+rows+'</tbody></table></div></section>';
}
function previousRoundsMarkup(result){
 if(!result.previous_rounds.length)return '';
 const names=new Map(result.players.map(p=>[p.account_id,p.username]));
 return '<section class="result-panel"><span class="eyebrow">更早完成</span><h2>历史轮次</h2><div class="previous-rounds">'+
  result.previous_rounds.map(r=>{
   const scores=[...r.players].sort((a,b)=>a.seat_index-b.seat_index)
    .map(p=>'<span>'+esc(names.get(p.account_id)||'玩家')+' <b>'+esc(p.round_score)+'</b></span>').join('');
   return '<div class="previous-round"><strong>第 '+esc(r.round_number)+' 轮</strong><small>CABO：'+
    (r.cabo_caller_account_id?esc(names.get(r.cabo_caller_account_id)||'玩家'):'—')+'</small><div>'+scores+'</div></div>';
  }).join('')+'</div></section>';
}
function resultMarkup(s){
 const toolbar='<div class="real-table-toolbar">'+
  button('刷新结果','realGameRefreshResult','small quiet')+
  (s.terminal?button('返回房间','realGameBackToRoom','small quiet'):'')+
  (s.view&&!s.terminal?button('返回对局','realGameCloseResult','small quiet'):'')+
  button('返回账号','realGameBack','small quiet')+'</div>';
 const header='<div class="game-header"><div><span class="eyebrow">真实对局 · 结算</span><h1>'+
  (s.result?.state==='Completed'?'对局结束':s.result?.state==='Aborted'?'对局已中止':'对局结果')+'</h1></div>'+toolbar+'</div>';
 if(!s.result&&s.resultLoading)return '<div class="game-shell real-table">'+header+statePanel({eyebrow:'GAME RESULT',title:'正在读取结算',busy:true,
  body:'<p role="status">正在从服务器获取对局结果…</p><p class="hint">读取失败不会改变服务器上的对局结果。</p>',
  actions:button('返回账号','realGameBack','quiet')})+'</div>';
 if(!s.result)return '<div class="game-shell real-table">'+header+statePanel({tone:'error',eyebrow:'GAME RESULT',title:'无法读取结算',
  error:s.resultError||s.error||'结果暂不可用。',
  body:'<p class="hint">重试只重新读取服务器结果，不会修改对局。</p>',
  actions:button('重试读取结果','realGameRefreshResult','primary')+button('返回房间','realGameBackToRoom','outline')+button('返回账号','realGameBack','quiet')})+'</div>';
 const r=s.result,players=resultPlayers(r),winners=resultWinners(r);
 const terminal=r.state!=='Playing';
 const status=terminal?(r.state==='Completed'?'完成':'中止'):'进行中';
 let banner;
 if(r.state==='Completed')banner='<div class="result-banner"><span class="eyebrow">WINNER</span><h2>'+esc(winners.length?winners.join('、'):'服务器未返回赢家')+'</h2><p>对局已完成，以下为服务器返回的最终结算。</p></div>';
 else if(r.state==='Aborted')banner='<div class="result-banner"><span class="eyebrow">ABORTED</span><h2>对局已被房主中止</h2><p>本局无赢家。'+(r.latest_completed_round?'以下为已完成轮次的历史结算。':'')+'</p></div>';
 else banner='<div class="result-banner"><span class="eyebrow">IN PROGRESS</span><h2>对局仍在进行</h2><p>当前第 '+esc(r.active_round_number??'—')+' 轮尚未结束；以下是已完成轮次与当前累计，不代表最终胜负。</p></div>';
 const progress='<section class="result-panel"><span class="eyebrow">累计进度</span><h2>玩家总分</h2><div class="result-table-wrap"><table class="result-table"><thead><tr><th scope="col">玩家</th><th scope="col">累计分</th><th scope="col">分数重置</th></tr></thead><tbody>'+
  players.map(p=>'<tr><th scope="row">'+esc(p.username)+'</th><td>'+esc(p.game_total)+'</td><td>'+(p.score_reset_used?'已使用':'未使用')+'</td></tr>').join('')+'</tbody></table></div></section>';
 const latest=r.latest_completed_round?roundResultMarkup(r, r.latest_completed_round):
  '<section class="result-panel"><span class="eyebrow">最近完成的轮次</span><h2>尚无已完成轮次</h2><p>服务器未返回已完成轮次，因此没有可展示的牌面结算。</p></section>';
 const error=s.resultError?'<p class="real-table-error" role="alert">'+esc(s.resultError)+'</p>':'';
 return '<div class="game-shell real-table result-shell">'+header+'<div class="result-status"><span class="phase-chip">'+esc(status)+'</span>'+
  (r.state==='Playing'?'<span class="hint">第 '+esc(r.active_round_number??'—')+' 轮进行中</span>':'<span class="hint">结果来自服务器</span>')+'</div>'+error+
  banner+progress+latest+previousRoundsMarkup(r)+
  '<div class="real-table-bottom"><span class="connection '+(s.wsConnected?'connected':'disconnected')+'">● '+(s.wsConnected?'已连接':'未连接')+'</span>'+toolbar+'</div></div>';
}
export function realGameMarkup(s){
 if(s.showResult||s.terminal)return resultMarkup(s);
 const g=s.view;
 const toolbar='<div class="real-table-toolbar">'+button('同步状态','realGameRefresh','small quiet')+
  (g?button('查看结果','realGameResult','small quiet'):'')+button('返回账号','realGameBack','small quiet')+'</div>';
 if(!g)return '<div class="game-shell real-table"><div class="game-header"><div><span class="eyebrow">真实对局</span><h1>真实 CABO 对局</h1></div>'+toolbar+'</div>'+
  statePanel({tone:s.error?'error':'info',eyebrow:'GAME VIEW',title:s.error?'暂时无法读取对局':'正在验证游戏访问资格',
   error:s.error,busy:!s.error&&s.loading,
   body:s.error?'<p class="hint">读取失败不会改变服务器上的对局状态；可以重试或返回账号。</p>'
    :'<p role="status">正在从服务器读取权威 GameView…</p><p class="hint">页面只展示服务器返回的视图。</p>',
   actions:button('重试读取','realGameRefresh','primary')+button('返回账号','realGameBack','quiet')})+'</div>';
 const me=g.players.find(p=>p.account_id===g.viewer_account_id);
 if(!me)return '<div class="game-shell real-table"><div class="game-header"><div><span class="eyebrow">真实对局</span><h1>真实 CABO 对局</h1></div>'+toolbar+'</div>'+
  statePanel({tone:'error',eyebrow:'GAME VIEW',title:'无法确认当前玩家',
   error:'服务器返回的玩家列表不包含当前登录账号。',
   body:'<p class="hint">可以重新同步；如果持续出现，请返回账号核对登录身份。</p>',
   actions:button('重新同步','realGameRefresh','primary')+button('返回账号','realGameBack','quiet')})+'</div>';
 const initial=g.phase==='InitialPeek',settling=g.phase==='Settling',finalTurns=g.phase==='FinalTurns';
 const active=initial&&s.peekAllowed;
 const confirmed=new Set(initial?[...me.initial_peek_confirmed_positions,...s.acceptedPositions]:[]);
 const count=confirmed.size;
 const acting=g.active_turn?.acting_account_id;
 const locked=!!s.command||s.outcomeUnknown;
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
 const opponents=others.map((p,i)=>'<div class="opponent pos-'+positions[i]+'"><div class="opponent-name"><span class="player-bubble">'+esc(p.username[0]||'?')+'</span><strong>'+esc(p.username)+'</strong>'+mark(p)+'</div><div class="mini-hand">'+cards(p,false)+'</div><small>'+p.hand_cards.length+' 张牌</small></div>').join('');
 const panel=actionPanel(s,g,me,{initial,settling,acting,active,confirmed});
 let actions=panel.actions||'';
 if(s.outcomeUnknown)actions=button('重试原请求','realGameRetry','gold')+actions;
 const feedback=s.error?'<p class="real-table-error" role="alert">'+esc(s.error)+'</p>':s.command&&!s.outcomeUnknown?'<p role="status">正在等待服务器确认操作…</p>':'';
 const timer=initial?timeText(s.remainingSeconds):s.turnRemainingSeconds!=null?timeText(s.turnRemainingSeconds):'—';
 const finalBanner=finalTurns?'<section class="final-turns-banner"><strong>最后行动阶段</strong><span>CABO 呼叫者：'+esc(g.cabo_caller_account_id?playerName(g,g.cabo_caller_account_id):'待确认')+'</span><span>剩余最后行动：'+
  esc(g.final_turns_remaining_account_ids.length?g.final_turns_remaining_account_ids.map(id=>playerName(g,id)).join('、'):'无')+'</span></section>':'';
 const drawer=initial?'初始查看':settling?'轮次结算':finalTurns?'最后行动':acting===me.account_id?'你的回合':'等待行动';
 return '<div class="game-shell real-table"><div class="game-header"><div><span class="eyebrow">真实对局'+(g.active_turn?' · 回合 '+esc(g.active_turn.turn_number):'')+'</span><h1>'+(initial?'初始查看手牌':settling?'轮次结算':finalTurns?'最后行动':'回合进行中')+'</h1></div><div class="game-meta"><span class="phase-chip">'+esc(phaseLabel(g.phase))+'</span><span class="timer" data-real-game-timer role="timer" aria-live="off">⏱ '+esc(timer)+'</span></div></div>'+
  '<div class="table-zone"><div class="game-felt"><div class="felt-outline"></div><div class="top-players">'+opponents+'</div>'+
  '<div class="piles"><div class="pile-slot"><button type="button" class="deck'+(canDraw(s,g,me)?' interactive':'')+'" '+(canDraw(s,g,me)?'data-action="realGameDraw"':'disabled')+' aria-label="抽牌堆，'+(canDraw(s,g,me)?'可抽牌：':'')+esc(g.draw_pile.card_count)+' 张"><span>CABO</span></button><span>抽牌堆 · '+esc(g.draw_pile.card_count)+'</span></div>'+
  '<div class="pile-slot"><button type="button" class="deck discarded'+(canTake(s,g,me)?' interactive':'')+'" '+(canTake(s,g,me)?'data-action="realGameTakeDiscard"':'disabled')+' aria-label="弃牌堆顶牌'+(g.discard_pile.top_card_value!=null?'：'+esc(g.discard_pile.top_card_value):'为空')+(canTake(s,g,me)?'，可取牌':'')+'"><span>'+esc(g.discard_pile.top_card_value??'—')+'</span></button><span>弃牌堆 · '+esc(g.discard_pile.card_count)+'</span></div></div>'+
  '<div class="self-seat"><div class="self-name"><span class="player-bubble">你</span><strong>'+esc(me.username)+'</strong>'+mark(me)+'</div><div class="self-hand">'+cards(me,true)+'</div><small>'+me.hand_cards.length+' 张牌</small></div></div></div>'+
  abilityLegendMarkup+
  finalBanner+
  '<section class="action-panel'+(panel.privateMarkup||panel.extra?' has-detail':'')+'" aria-live="polite"><div><span class="eyebrow">'+esc(drawer)+'</span><h2>'+esc(panel.title)+'</h2><p>'+esc(panel.description)+'</p>'+feedback+
  (panel.privateMarkup||'')+(panel.extra?'<div class="ability-targets">'+panel.extra+'</div>':'')+
  (s.abilityRemainingSeconds!=null?'<p class="ability-clock">能力倒计时：<span data-real-game-ability-timer role="timer">'+esc(timeText(s.abilityRemainingSeconds))+'</span></p>':'')+
  '</div><div class="action-buttons">'+actions+'</div></section>'+
  '<div class="real-table-bottom"><span class="connection '+(s.wsConnected?'connected':'disconnected')+'">● '+(s.wsConnected?'已连接':'未连接')+'</span>'+toolbar+'</div></div>';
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
