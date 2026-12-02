import test from 'node:test';
import assert from 'node:assert/strict';
import {runInNewContext} from 'node:vm';
import {readFileSync} from 'node:fs';
import {createRealRoomState} from '../src/real-room-state.js';

const appSource=readFileSync(new URL('../src/app.js',import.meta.url),'utf8').replace(/^import .*$/gm,'');
const account={id:'123e4567-e89b-12d3-a456-426614174001',username:'Alice',email:'alice@example.com'};
function storage(){
 const data=new Map();
 return {getItem:key=>data.get(key)||null,setItem:(key,value)=>data.set(key,value),removeItem:key=>data.delete(key)};
}
async function boot(){
 const listeners=[];const calls=[];
 const fakeGame={
  state:{context:null},
  completePlacement(choice){calls.push(choice);return Promise.resolve(true);},
  reset(){},pauseNotifications(){},onReturn(){},sync(){}
 };
 const root={
  innerHTML:'',
  addEventListener(type,fn){listeners.push([type,fn]);},
  querySelectorAll(){return[];},
  querySelector(selector){
   if(selector==='.app-shell')return {insertAdjacentHTML(){}};
   if(selector==='[data-real-game-confirm]')return {remove(){}};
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
  createRealRoomState,createRealGameState:()=>fakeGame,
  realGameMarkup:()=>'GAME',timeText:()=>'00:00',cardAbility:()=>null,
  setTimeout:()=>1,clearTimeout(){},setInterval(){return 1;},clearInterval(){},
  FormData:class{constructor(){this.fields={};}*[Symbol.iterator](){yield*[];}}
 };
 runInNewContext(appSource,ctx);
 for(let i=0;i<8;i++)await new Promise(resolve=>setImmediate(resolve));
 const clickFns=listeners.filter(([type])=>type==='click').map(([,fn])=>fn);
 const click=action=>{
  const el={disabled:false,dataset:{action}};
  for(const fn of clickFns)fn({target:{closest:()=>el}});
 };
 return {game:fakeGame,click,calls,seen:()=>JSON.parse(JSON.stringify(calls))};
}

test('Placement side clicks translate the server task into the contract choice kind',async()=>{
 const ui=await boot();
 ui.game.state.context={replace_placement:{task:'ChooseMainCardSide',decision_token:'t'}};
 ui.click('realGamePlacementSide:Left');
 assert.deepEqual(ui.seen(),[{kind:'MainCardSide',side:'Left'}]);
 ui.click('realGamePlacementSide:Right');
 assert.deepEqual(ui.seen().at(-1),{kind:'MainCardSide',side:'Right'});
 ui.game.state.context={replace_placement:{task:'ChoosePenaltyCardSide',decision_token:'t'}};
 ui.click('realGamePlacementSide:Right');
 assert.deepEqual(ui.seen().at(-1),{kind:'PenaltyCardSide',side:'Right'});
});

test('Placement clicks are ignored outside the matching tasks',async()=>{
 const ui=await boot();
 ui.game.state.context={replace_placement:{task:'ChooseNewCardPosition',candidate_positions:[0,1]}};
 ui.click('realGamePlacementSide:Left');
 assert.equal(ui.calls.length,0);
 ui.click('realGamePlacementPosition:1');
 assert.deepEqual(ui.seen(),[{kind:'NewCardPosition',position:1}]);
 ui.game.state.context=null;
 ui.click('realGamePlacementSide:Left');
 assert.equal(ui.calls.length,1);
});
