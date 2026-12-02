import test from 'node:test';
import assert from 'node:assert/strict';
import { createAuthApi, getAuthApiBaseUrl, AuthApiError } from '../src/auth-api.js';
import { readFileSync } from 'node:fs';
const response=(status,body=null)=>({status,async json(){if(body===null)throw Error('no JSON');return body;}});
const account={id:'00000000-0000-4000-8000-000000000001',username:'Alice',created_at:'2026-11-11T00:00:00Z'};
test('GET /auth/me restores public Account using Hub cookies, without body',async()=>{
 let call;
 const api=createAuthApi({fetchImpl:async(url,init)=>{call={url,init};return response(200,account);}});
 assert.deepEqual(await api.getMe(),account);
 assert.equal(call.url,'http://localhost:8000/auth/me');
 assert.equal(call.init.method,'GET');
 assert.equal(call.init.credentials,'include');
 assert.equal(call.init.cache,'no-store');
 assert.equal(call.init.body,undefined);
 assert.equal(call.init.headers.Accept,'application/json');
});
test('Hub session projection never forwards extra fields such as tokens or email',async()=>{
 let call;
 const api=createAuthApi({fetchImpl:async(url,init)=>{call={url,init};
  return response(200,{...account,email:'alice@example.com',token:'should-not-leak'});}});
 const me=await api.getMe();
 assert.deepEqual(me,account);
 assert.equal(call.url,'http://localhost:8000/auth/me');
});
test('API base URL is configurable and excludes credentials / unsafe schemes',()=>{
 assert.equal(getAuthApiBaseUrl({}),'http://localhost:8000');
 assert.equal(getAuthApiBaseUrl({CABO_API_BASE_URL:'https://dev.cabo.example/'}),'https://dev.cabo.example');
 for(const value of ['javascript:alert(1)','https://user:pass@example.com/','https://api.example.com/auth','https://example.com/?token=x']){
  assert.throws(()=>getAuthApiBaseUrl({CABO_API_BASE_URL:value}));
 }
});
test('401 reports an invalid Hub session so the UI can redirect to the hub',async()=>{
 const api=createAuthApi({fetchImpl:async()=>response(401,{code:'INVALID_COOKIE'})});
 await assert.rejects(api.getMe(),error=>error instanceof AuthApiError&&error.status===401&&error.code==='INVALID_COOKIE');
});
test('origin rejection and unavailable hub are surfaced without server detail',async()=>{
 let api=createAuthApi({fetchImpl:async()=>response(403,{detail:'secret origin'})});
 await assert.rejects(api.getMe(),error=>error.status===403&&!error.message.includes('secret'));
 api=createAuthApi({fetchImpl:async()=>response(503,{detail:'internal trace'})});
 await assert.rejects(api.getMe(),error=>error.status===503&&error.message.includes('暂不可用')&&!error.message.includes('internal'));
});
test('network failure and malformed responses do not leak request details',async()=>{
 let api=createAuthApi({fetchImpl:async()=>{throw Error('Cookie: secret');}});
 await assert.rejects(api.getMe(),error=>error.code==='NETWORK_ERROR'&&!error.message.includes('secret'));
 api=createAuthApi({fetchImpl:async()=>response(200,{id:'id',token:'should-not-leak'})});
 await assert.rejects(api.getMe(),error=>error.code==='INVALID_RESPONSE');
 api=createAuthApi({fetchImpl:async()=>response(200,null)});
 await assert.rejects(api.getMe(),error=>error.code==='INVALID_RESPONSE');
});
test('UI restores the Hub session and never renders a local login form',()=>{
 const app=readFileSync(new URL('../src/app.js',import.meta.url),'utf8');
 assert.match(app,/realAuthState='checking'/);
 assert.match(app,/await createAuthApi\(\)\.getMe\(\)/);
 assert.doesNotMatch(app,/auth\/login|auth\/register|auth\/logout/);
 assert.doesNotMatch(app,/data-auth/);
 assert.doesNotMatch(app,/Mock 演示使用独立的本地演示身份/);
 assert.doesNotMatch(app,/gateway/);
});
test('unauthenticated visitors are sent to the hub auth page with a return URL',()=>{
 const app=readFileSync(new URL('../src/app.js',import.meta.url),'utf8');
 assert.match(app,/realAuthState==='redirecting'/);
 assert.match(app,/new URL\('\/auth\.html',location\.origin\)/);
 assert.match(app,/searchParams\.set\('return_to',location\.href\)/);
 assert.match(app,/location\.assign\(url\)/);
});
test('the account header offers a hub lobby return instead of local logout',()=>{
 const app=readFileSync(new URL('../src/app.js',import.meta.url),'utf8');
 assert.match(app,/返回大厅/);
 assert.doesNotMatch(app,/data-action="[^"]*[Ll]ogout/);
 assert.doesNotMatch(app,/realLogout/);
 assert.doesNotMatch(app,/realAccount\.email/);
});
