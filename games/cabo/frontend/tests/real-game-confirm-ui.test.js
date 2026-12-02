import test from 'node:test';
import assert from 'node:assert/strict';
import {runInNewContext} from 'node:vm';
import {readFileSync} from 'node:fs';
import {createRealRoomState} from '../src/real-room-state.js';
import {createRealGameState} from '../src/real-game-state.js';

const appSource=readFileSync(new URL('../src/app.js',import.meta.url),'utf8').replace(/^import .*$/gm,'');
const account={id:'123e4567-e89b-12d3-a456-426614174001',username:'Alice',email:'alice@example.com'};
function storage(){
 const data=new Map();
 return {getItem:key=>data.get(key)||null,setItem:(key,value)=>data.set(key,value),removeItem:key=>data.delete(key)};
}
async function boot(){
 let inserted='',fullRedraws=0;
 const removed=[];
 const root={
  innerHTML:'',
  addEventListener(){},
  querySelectorAll(){return[];},
  querySelector(selector){
   if(selector==='.app-shell')return {insertAdjacentHTML(position,value){
    assert.equal(position,'beforeend');
    inserted+=value;
   }};
   if(selector==='[data-real-game-confirm]')return {remove(){removed.push('veil');}};
   return null;
  }
 };
 const ctx={
  document:{querySelector:()=>root,visibilityState:'visible',addEventListener(){}},
  window:{sessionStorage:storage(),addEventListener(){}},
  gateway:{snapshot:()=>({account:null,room:null,game:null,connection:'disconnected'}),send:async()=>({status:'Accepted'})},
  assertCompatible:value=>value,formatRemaining:()=>'-',
  passwordsMatch:(left,right)=>left===right,passwordConfirmationFeedback:()=>'',
  resendSecondsRemaining:()=>0,VERIFICATION_COOLDOWN_MS:60000,
  createAuthApi:()=>({getMe:async()=>account,logout:async()=>null}),
  createHubSessionKeepalive:()=>({start(){},stop(){},ping:async()=>true}),
  createRoomApi:()=>({getCurrentRoom:async()=>null}),
  createRoomSocket:()=>({connect(){return true;},close(){}}),
  createGameApi:()=>({}),
  createGameSocket:()=>({connect(){return true;},close(){}}),
  createRealRoomState,createRealGameState,
  realGameMarkup:()=>'GAME',timeText:()=>'00:00',
  cardAbility:()=>null,
  setTimeout:()=>1,clearTimeout(){},setInterval(){return 1;},clearInterval(){},
  FormData:class{constructor(){this.fields={};}*[Symbol.iterator](){yield*[];}}
 };
 runInNewContext(appSource+'\n;globalThis.__openGameConfirm=openGameConfirm;'+
  'globalThis.__dismissGameConfirm=dismissGameConfirm;globalThis.__approveGameConfirm=approveGameConfirm;'+
  'globalThis.__hasGameConfirm=()=>!!gameConfirm;',ctx);
 for(let i=0;i<8;i++)await new Promise(resolve=>setImmediate(resolve));
 Object.defineProperty(root,'innerHTML',{
  configurable:true,
  get:()=>root.__html||'',
  set:value=>{fullRedraws++;root.__html=value;}
 });
 return {root,open:ctx.__openGameConfirm,dismiss:ctx.__dismissGameConfirm,approve:ctx.__approveGameConfirm,
  has:ctx.__hasGameConfirm,inserted:()=>inserted,removed,redraws:()=>fullRedraws};
}

test('Calling CABO confirms through the ivory game dialog, not window.confirm',async()=>{
 const ui=await boot();
 let approved=0;
 ui.open({title:'呼叫 CABO',message:'确认呼叫 CABO？本轮将进入最后行动。',confirmLabel:'确认呼叫',
  onApprove:()=>approved++},null);
 const markup=ui.inserted();
 assert.match(markup,/data-real-game-confirm/);
 assert.match(markup,/class="modal confirm-modal"/);
 assert.match(markup,/role="dialog"/);
 assert.match(markup,/aria-modal="true"/);
 assert.match(markup,/呼叫 CABO/);
 assert.match(markup,/确认呼叫 CABO？本轮将进入最后行动。/);
 assert.match(markup,/data-action="realGameConfirmCancel" data-modal-cancel>取消</);
 assert.match(markup,/data-action="realGameConfirmApprove">确认呼叫</);
 assert.match(markup,/class="primary"/);
 assert.doesNotMatch(markup,/无权限|undefined|null/);
 assert.equal(ui.has(),true);
 assert.equal(ui.redraws(),0,'opening the confirmation must not rebuild the game shell');
});

test('Cancel closes the confirmation without approving; approve runs once after closing',async()=>{
 const ui=await boot();
 let approved=0;
 const confirmation={title:'结束初始查看',message:'还有 1 次查看机会，结束后将作废。确认结束？',
  confirmLabel:'结束查看',onApprove:()=>approved++};
 ui.open(confirmation,null);
 ui.dismiss();
 assert.equal(approved,0);
 assert.equal(ui.has(),false);
 assert.equal(ui.removed.length,1);
 ui.open(confirmation,null);
 ui.approve();
 assert.equal(approved,1);
 assert.equal(ui.has(),false);
 assert.equal(ui.removed.length,2);
 ui.approve();
 assert.equal(approved,1,'approve without a pending confirmation is a no-op');
});

test('Confirmation title and message are escaped server-independent text',async()=>{
 const ui=await boot();
 ui.open({title:'<b>呼叫</b>',message:'确认 <script>alert(1)</script>',confirmLabel:'确认',onApprove(){}},null);
 const markup=ui.inserted();
 assert.match(markup,/&lt;b&gt;呼叫&lt;\/b&gt;/);
 assert.doesNotMatch(markup,/<script>/);
});
