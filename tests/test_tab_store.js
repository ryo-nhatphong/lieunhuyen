const assert=require('node:assert/strict');
const vm=require('node:vm'),fs=require('node:fs');
const TabStore=require('../frontend/tab_store.js');
(async()=>{
 const s=new TabStore(),a=s.create('a'),b=s.create('b');
 a.data.value=1;a.config.foo='a';a.logs.push('A');
 assert.equal(b.data.value,undefined);assert.equal(b.config.foo,undefined);assert.equal(b.logs.length,0);
 const before=a;s.activate('b');assert.equal(s.tabs.a,before);
 await new Promise(resolve=>setTimeout(()=>{s.complete('a','job',42);resolve();},10));
 assert.equal(s.tabs.a.tasks.get('job').result,42);assert.equal(b.tasks.size,0);assert.equal(s.activeTabId,'b');
 await assert.rejects(s.close('a',async()=>{throw Error('offline')}));assert.equal(s.tabs.a,a);assert.equal(a.closing,false);
 let release;const pending=s.close('a',()=>new Promise(r=>release=r));assert.throws(()=>s.activate('a'));assert.equal(s.complete('a','late',99),false);release();await pending;
 assert.equal(s.tabs.a,undefined);assert.equal(s.tabs.b,b);assert.equal(s.complete('a','late',99),false);
 vm.runInNewContext(fs.readFileSync(require.resolve('../frontend/tab_store.js'),'utf8'),{globalThis:{}});
 console.log('PASS tab isolation, keep-alive, delayed completion, close failure and late callbacks');
})().catch(e=>{console.error(e);process.exit(1)});
