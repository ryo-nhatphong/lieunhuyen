'use strict';
const workspaces = new TabStore();
window.workspaces = workspaces;
const stageModes = ['download','translate','editor','publish'];
const stageLabel = mode => (window.t ? window.t('stage.' + mode) : mode);
const byId = id => document.getElementById(id);
let serial = 0;
function persist(){
 const payload={activeTabId:workspaces.activeTabId,tabs:Object.values(workspaces.tabs).map(t=>({tabId:t.tabId,title:t.title,project:t.project,mode:t.views.get(t.activeView)?.mode || 'download'}))};
 localStorage.setItem('cw-workspace-tabs',JSON.stringify(payload));
 fetch('/api/tabs/session',{method:'PUT',headers:{'Content-Type':'application/json','X-Cineweave':'workspace'},body:JSON.stringify(payload)}).catch(()=>{});
}
function report(error){byId('tabError').hidden=false;byId('tabError').textContent=error.message || String(error);}
async function lifecycle(id, method){
 const r=await fetch('/api/tabs/'+id,{method,headers:{'X-Cineweave':'workspace'}});
 if(!r.ok)throw Error((await r.json()).detail || (window.t ? window.t('tabs.updateErr') : 'Could not update tab'));
}
function renderTabs(){
 byId('tabBar').replaceChildren();
 for(const tab of Object.values(workspaces.tabs)){
  const row=document.createElement('div');row.className='workspace-tab';row.setAttribute('role','tab');row.setAttribute('aria-selected',String(tab.tabId===workspaces.activeTabId));row.dataset.tabId=tab.tabId;
  const title=document.createElement('button');title.className='label';title.textContent=tab.title;title.title=tab.title;title.disabled=tab.closing;title.onclick=()=>activate(tab.tabId);
  const close=document.createElement('button');close.className='close';close.textContent='×';close.setAttribute('aria-label',(window.t ? window.t('shell.closeTab') : 'Close')+' '+tab.title);close.disabled=tab.closing;close.onclick=()=>closeTab(tab.tabId).catch(report);
  row.append(title,close);byId('tabBar').append(row);
 }
 for(const tab of Object.values(workspaces.tabs))for(const [key,pane] of tab.views) pane.frame.hidden=tab.tabId!==workspaces.activeTabId || key!==tab.activeView;
 const active=workspaces.tabs[workspaces.activeTabId];
 for(const b of byId('viewStages').querySelectorAll('button')){const isActive=active?.views.get(active.activeView)?.mode===b.dataset.mode;b.disabled=!active || active.closing;b.classList.toggle('active',isActive);b.setAttribute('aria-current',isActive?'page':'false');}
}
function activate(id){workspaces.activate(id);renderTabs();persist();}
async function createTab(mode='download',project='',restored=null){
 const id=restored?.tabId || crypto.randomUUID();await lifecycle(id,'POST');
 const tab=workspaces.create(id);tab.title='Tab '+(++serial);tab.files=[];tab.timeline={};tab.project=project;
 if(restored?.title)tab.title=restored.title;
 openView(id,mode,project);return id;
}
function openView(id,mode,project){
 const tab=workspaces.tabs[id];if(!tab || tab.closing)return;
 if(!stageModes.includes(mode))mode='download';
 project=project || tab.project || '';if(project)tab.project=project;
 const key=mode+':'+project;
 if(!tab.views.has(key)){
  const url=new URL(mode==='translate'?'/':'/workspace.html',location.origin);
  url.searchParams.set('embedded','1');url.searchParams.set('tab_id',id);url.searchParams.set('view',mode);if(project)url.searchParams.set('project',project);
  const frame=document.createElement('iframe');frame.title=tab.title+' — '+stageLabel(mode);frame.dataset.tabId=id;frame.src=url.href;
  frame.setAttribute('sandbox','allow-scripts allow-same-origin allow-forms allow-downloads allow-modals');
  tab.views.set(key,{frame,mode,project,state:{}});byId('panes').append(frame);
 }
 tab.activeView=key;
 // Background handoffs must never steal focus from another workspace.
 renderTabs();
 persist();
}
async function closeTab(id){
 const tab=workspaces.tabs[id];if(!tab || tab.closing)return;
 // Save every view before cancellation; failure keeps the workspace intact.
 const closing=workspaces.close(id,async state=>{
  for(const pane of state.views.values())await pane.frame.contentWindow.cinePrepareClose?.();
  await lifecycle(id,'DELETE');
  for(const pane of state.views.values()){pane.frame.contentWindow.cineDispose?.();pane.frame.remove();}
  state.views.clear();state.tasks.clear();state.logs.length=0;
 });renderTabs();
 try{await closing;}finally{renderTabs();persist();}
 if(!workspaces.activeTabId)await createTab();
}
function external(url){byId('externalUrl').value=url;byId('externalLink').showModal();}
window.cineShell={createTab,activate,openView,closeTab,external};
window.addEventListener('message',e=>{
 if(e.origin!==location.origin)return;
 const msg=e.data || {},tab=workspaces.tabs[msg.tabId];
 if(!tab || tab.closing || ![...tab.views.values()].some(p=>p.frame.contentWindow===e.source))return;
 if(msg.type==='open-view')openView(tab.tabId,msg.mode,msg.project);
 if(msg.type==='external')external(msg.url);
 if(msg.type==='project-title' && msg.title){tab.title=String(msg.title).trim().slice(0,48);renderTabs();persist();}
});
function renderViewStages(){
 const host=byId('viewStages');if(!host)return;
 host.replaceChildren();
 stageModes.forEach((mode,idx)=>{
  const b=document.createElement('button');b.textContent=stageLabel(mode);b.dataset.mode=mode;b.onclick=()=>openView(workspaces.activeTabId,mode);host.append(b);
  if(idx<stageModes.length-1){const sep=document.createElement('span');sep.className='view-sep';sep.setAttribute('aria-hidden','true');sep.textContent='›';host.append(sep);}
 });
 renderTabs();
}
function syncLangButtons(){
 const cur=window.CineI18n?.getLang() || 'en';
 document.querySelectorAll('.lang-btn[data-lang]').forEach(btn=>btn.classList.toggle('active',btn.dataset.lang===cur));
}
document.querySelectorAll('.lang-btn[data-lang]').forEach(btn=>{
 btn.addEventListener('click',()=>window.CineI18n?.setLang(btn.dataset.lang));
});
window.CineI18n?.onChange(()=>{renderViewStages();syncLangButtons();});
renderViewStages();
syncLangButtons();
// Desktop frameless window bridge (only activates inside PyQt6 desktop_app.py)
window.cineWindowState=state=>{
 if(!state)return;
 document.documentElement.classList.toggle('win-maximized',Boolean(state.maximized));
 document.documentElement.classList.toggle('win-inactive',state.active===false);
 const maxBtn=byId('btnWinMax');
 if(maxBtn){const lbl=window.t(state.maximized?'shell.winRestore':'shell.winMax');maxBtn.title=lbl;maxBtn.setAttribute('aria-label',lbl);}
};
window.cineWindowReady=()=>{
 if(!window.cineWindow)return;
 document.documentElement.classList.add('win-desktop');
 const ctrl=byId('winControls');if(ctrl)ctrl.hidden=false;
};
byId('btnWinMin')?.addEventListener('click',()=>window.cineWindow?.minimize());
byId('btnWinMax')?.addEventListener('click',()=>window.cineWindow?.toggleMaximize());
byId('btnWinClose')?.addEventListener('click',()=>window.cineWindow?.closeWindow());
for(const dragEl of [byId('titlebarDrag'),byId('titlebarBrand')]){
 if(!dragEl)continue;
 dragEl.addEventListener('mousedown',e=>{if(e.button===0 && window.cineWindow){e.preventDefault();window.cineWindow.startDrag();}});
 dragEl.addEventListener('dblclick',e=>{if(window.cineWindow){e.preventDefault();window.cineWindow.toggleMaximize();}});
}
document.querySelectorAll('.win-edge[data-resize]').forEach(edge=>{
 edge.addEventListener('mousedown',e=>{if(e.button===0 && window.cineWindow){e.preventDefault();window.cineWindow.startResize(edge.dataset.resize);}});
});
byId('addTab').onclick=()=>createTab().catch(report);
byId('copyUrl').onclick=()=>navigator.clipboard.writeText(byId('externalUrl').value).catch(report);
byId('closeExternal').onclick=()=>byId('externalLink').close();
document.addEventListener('keydown',e=>{if(e.ctrlKey && e.key==='t'){e.preventDefault();createTab().catch(report);}if(e.ctrlKey && e.key==='w'){e.preventDefault();closeTab(workspaces.activeTabId).catch(report);}});
const initial=new URLSearchParams(location.search);
(async()=>{
 let saved;try{saved=JSON.parse(localStorage.getItem('cw-workspace-tabs') || 'null');}catch{}
 if(!saved?.tabs?.length){
  try{
   const r=await fetch('/api/tabs/session');
   if(r.ok){
    const remote=await r.json();
    if(remote?.tabs?.length)saved=remote;
   }
  }catch{}
 }
 for(const entry of saved?.tabs || []){
  try{await createTab(entry.mode,entry.project,entry);}catch(error){report(error);}
 }
 if(workspaces.tabs[saved?.activeTabId])activate(saved.activeTabId);
 if(!workspaces.activeTabId)await createTab(initial.get('view') || 'download',initial.get('project') || '');
})().catch(report);
