/* Loaded before any view controller. Each retained document belongs to one tab. */
(() => {
 const query=new URLSearchParams(location.search),tabId=query.get('tab_id');
 if(window===parent && !query.has('embedded')){
  const url=new URL('/tabs.html',location.origin);url.searchParams.set('view',query.get('view') || (location.pathname==='/workspace.html'?'download':'translate'));if(query.get('project'))url.searchParams.set('project',query.get('project'));location.replace(url.href);return;
 }
 window.cineTabId=tabId;
 if(tabId)document.documentElement.classList.add("workspace-embedded");
 const tab=tabId && parent.workspaces?.tabs[tabId];
 const pane=tab && [...tab.views.values()].find(p=>p.frame.contentWindow===window);
 window.CineWorkspaceState=pane?.state || {};
 window.cineExpose=value=>{if(pane)pane.state=value;};
 window.cineProject=(pid,title)=>{
  if(tab && pid){
   tab.project=pid;
   if(title)parent.postMessage({type:'project-title',tabId,title},location.origin);
   if(pane){
    const oldEntry=[...tab.views.entries()].find(([,p])=>p===pane);
    const newKey=pane.mode+':'+pid;
    if(oldEntry && oldEntry[0]!==newKey){
     tab.views.delete(oldEntry[0]);
     pane.project=pid;
     tab.views.set(newKey,pane);
     if(tab.activeView===oldEntry[0])tab.activeView=newKey;
    }
   }
  }
 };
 const controllers=new Set(),xhrs=new Set(),disposeHooks=new Set(),rawFetch=window.fetch.bind(window);
 let disposed=false;
 window.cineOnDispose=fn=>{if(typeof fn==='function')disposeHooks.add(fn);};
 window.tabUrl=value=>{
  if(value===null || value===undefined || value==='')return '';
  const url=new URL(value,location.href);
  if(tabId && url.origin===location.origin && url.pathname.startsWith('/api/'))url.searchParams.set('tab_id',tabId);
  return url.href;
 };
 window.fetch=async(input,options={})=>{
  if(disposed)throw new DOMException('Tab closed','AbortError');
  const url=new URL(typeof input==='string'?input:input.url,location.href);
  if(!tabId || url.origin!==location.origin || !url.pathname.startsWith('/api/'))return rawFetch(input,options);
  const controller=new AbortController();controllers.add(controller);
  const headers=new Headers(input instanceof Request?input.headers:undefined);
  new Headers(options.headers).forEach((v,k)=>headers.set(k,v));headers.set('X-Workspace-Tab',tabId);headers.set('X-Cineweave','workspace');
  const originalSignal=options.signal || (input instanceof Request?input.signal:null);
  const abort=()=>controller.abort();if(originalSignal?.aborted)abort();else originalSignal?.addEventListener('abort',abort,{once:true});
  const key=crypto.randomUUID();tab?.tasks.set(key,{status:'running',path:url.pathname});
  try{
   const result=await rawFetch(input,{...options,headers,signal:controller.signal});
   if(tab && !tab.closing){tab.tasks.set(key,{status:result.ok?'completed':'failed',path:url.pathname});tab.logs.push({path:url.pathname,status:result.status,time:Date.now()});if(tab.logs.length>200)tab.logs.shift();if(tab.tasks.size>200)tab.tasks.delete(tab.tasks.keys().next().value);}
   return result;
  }finally{controllers.delete(controller);originalSignal?.removeEventListener('abort',abort);}
 };
 window.cineDispose=()=>{
  disposed=true;
  for(const c of controllers)c.abort();controllers.clear();
  for(const x of xhrs){try{x.abort();}catch{}}xhrs.clear();
  for(const fn of disposeHooks){try{fn();}catch{}}disposeHooks.clear();
 };
 // Patch XMLHttpRequest so uploads (e.g. local video upload) carry tab headers and abort on close.
 const rawXhrOpen=XMLHttpRequest.prototype.open,rawXhrSend=XMLHttpRequest.prototype.send;
 XMLHttpRequest.prototype.open=function(method,url,...rest){
  this._cineUrl=url;
  return rawXhrOpen.call(this,method,url,...rest);
 };
 XMLHttpRequest.prototype.send=function(body){
  if(disposed)throw new DOMException('Tab closed','AbortError');
  try{
   const u=new URL(String(this._cineUrl||''),location.href);
   if(tabId && u.origin===location.origin && u.pathname.startsWith('/api/')){
    this.setRequestHeader('X-Workspace-Tab',tabId);
    this.setRequestHeader('X-Cineweave','workspace');
    xhrs.add(this);
    this.addEventListener('loadend',()=>xhrs.delete(this),{once:true});
   }
  }catch{}
  return rawXhrSend.call(this,body);
 };
 // Scope local drafts/markers as well; no storage events cross into other tabs.
 window.cineStorage={getItem:key=>localStorage.getItem((tabId||'legacy')+':'+key),setItem:(key,value)=>localStorage.setItem((tabId||'legacy')+':'+key,value)};
 window.cineOpen=value=>{
  const url=new URL(value,location.href);
  if(url.origin===location.origin && (url.pathname==='/' || url.pathname==='/workspace.html')){
   const msg={type:'open-view',tabId,mode:url.pathname==='/'?'translate':url.searchParams.get('view'),project:url.searchParams.get('project') || tab?.project};
   if(tab)parent.postMessage(msg,location.origin);else location.href=url.href;return null;
  }
  if(url.origin===location.origin && url.pathname.startsWith('/api/')){
   const a=document.createElement('a');a.href=tabUrl(url.href);a.download='';document.body.append(a);a.click();a.remove();return null;
  }
  if(tab)parent.postMessage({type:'external',tabId,url:url.href},location.origin);
  return null;
 };
 window.open=window.cineOpen;
 document.addEventListener('click',e=>{
  const a=e.target.closest?.('a');if(!a || !a.getAttribute('href'))return;
  const u=new URL(a.href,location.href);
  if(a.target==='_blank' || (u.origin===location.origin && ['/', '/workspace.html'].includes(u.pathname))){
   e.preventDefault();e.stopImmediatePropagation();cineOpen(a.href);
  }else if(tabId && u.origin===location.origin && u.pathname.startsWith('/api/') && !u.searchParams.has('tab_id')){
   a.href=window.tabUrl(a.href);
  }
 },true);
 // Media requests cannot carry fetch headers. Give them the same explicit owner.
 for(const ctor of [HTMLMediaElement,HTMLImageElement,HTMLSourceElement]){
  const desc=Object.getOwnPropertyDescriptor(ctor.prototype,'src');
  if(desc?.set)Object.defineProperty(ctor.prototype,'src',{...desc,set(value){desc.set.call(this,(value===null||value===undefined||value==='')?'':window.tabUrl(value));}});
 }
 const setAttribute=Element.prototype.setAttribute;
 Element.prototype.setAttribute=function(name,value){if(name==='src' && ['VIDEO','AUDIO','IMG','SOURCE'].includes(this.tagName))value=(value===null||value===undefined||value==='')?'':window.tabUrl(value);return setAttribute.call(this,name,value);};
})();
