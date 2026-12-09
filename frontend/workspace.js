'use strict';
const $ = id => document.getElementById(id);
const params = new URLSearchParams(location.search);
const mode = ['download','editor','publish'].includes(params.get('view')) ? params.get('view') : 'download';
const T = k => (window.t ? window.t(k) : k);
const titleKeys = {download:['dl.eyebrow','dl.title'],editor:['ed.eyebrow','ed.title'],publish:['pub.eyebrow','pub.title']};
function applyWorkspaceHeader(){
 $('step').textContent=T(titleKeys[mode][0]);$('title').textContent=T(titleKeys[mode][1]);$('subtitle').textContent='';
 document.title=T(titleKeys[mode][1])+' — CineWeave';
 $('navigation').replaceChildren();
 for(const [view,key] of [['download','stage.download'],['translate','stage.translate'],['editor','stage.editor'],['publish','stage.publish']]){
  const a=node('a',T(key),view===mode?'active':'');a.href=urlFor(view,params.get('project'));a.target='_blank';a.onclick=e=>{e.preventDefault();openView(view,current?.id);};$('navigation').append(a);
 }
}
let projectList=[], current=null, draft=null, image=null, selection=-1, dirty=false, saving=false, entries=[], undoStack=[], redoStack=[];
let noticeTimer, autosaveTimer;
let mergeSelection=[];
function notice(text, error=false){$('notice').textContent=text;$('notice').className=error?'error':'';$('notice').style.display='block';clearTimeout(noticeTimer);if(!error)noticeTimer=setTimeout(()=>{$('notice').style.display='none';},10000);}
async function api(path, options={}){
 const headers={'X-Cineweave':'workspace',...(options.headers||{})};
 if(options.body && !(options.body instanceof FormData)){headers['Content-Type']='application/json';options.body=JSON.stringify(options.body);}
 const r=await fetch(path,{...options,headers});let data;try{data=await r.json();}catch{throw Error('Máy chủ trả về dữ liệu không hợp lệ');}
 if(r.status===428){if(!$('gate').open)$('gate').showModal();}
 if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail||data));return data;
}
function action(id, fn){$(id).addEventListener('click',async()=>{const button=$(id);button.disabled=true;try{await fn();}catch(e){notice(e.message,true);}finally{button.disabled=false;}});}
function urlFor(view,pid){return view==='translate'?`/?project=${encodeURIComponent(pid||'')}`:`/workspace.html?view=${view}${pid?'&project='+encodeURIComponent(pid):''}`;}
function openView(view,pid){cineOpen(urlFor(view,pid),'_blank','width=1480,height=940');}
function node(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
function button(text,fn){const n=node('button',text);n.onclick=()=>Promise.resolve(fn()).catch(e=>notice(e.message,true));return n;}
applyWorkspaceHeader();$(mode).hidden=false;
window.CineI18n?.onChange(()=>{applyWorkspaceHeader();refreshProjects().catch(()=>{});refreshJobs().catch(()=>{});if(draft){if(mode==='editor')fillEditor();if(mode==='publish')fillPublish();}});
function episodeList(names){
 const details=node('details');
 details.append(node('summary', 'Danh sách '+names.length+' tập'));
 const list=node('ol');
 for(const name of names)list.append(node('li',name));
 details.append(list);
 return details;
}
async function refreshProjects(){
 projectList=await api('/api/workspace/projects');const chosen=$('project').value||params.get('project');$('project').replaceChildren();
 for(const p of projectList){const o=node('option',p.name);o.value=p.id;$('project').append(o);}
 if(projectList.some(p=>p.id===chosen))$('project').value=chosen;
 $('library').replaceChildren();for(const p of projectList){const item=node('div',undefined,'item');item.append(node('strong',p.name),node('span',p.id+' · '+(p.has_video?T('dl.hasVideo'):T('dl.metaOnly')),'small'));if(p.has_video){const label=node('label');const check=document.createElement('input');check.type='checkbox';check.dataset.mergeId=p.id;check.checked=mergeSelection.includes(p.id);check.onchange=()=>{mergeSelection=mergeSelection.filter(id=>id!==p.id);if(check.checked)mergeSelection.push(p.id);renderMergeOrder();};label.append(check,document.createTextNode(T('dl.selectMerge')));item.append(label);}const row=node('div',undefined,'row');if(p.has_video)row.append(button(T('stage.translate'),()=>openView('translate',p.id)));row.append(button(T('stage.editor'),()=>openView('editor',p.id)),button(T('stage.publish'),()=>openView('publish',p.id)));if(p.episode_names?.length)item.append(episodeList(p.episode_names));item.append(row);$('library').append(item);}
 renderMergeOrder();
 if(!current || current.id!==$('project').value)await selectProject();
}
async function selectProject(){
 if(dirty)await saveDraft();
 current=projectList.find(p=>p.id===$('project').value)||null;if(!current){notice('Chưa có dự án. Tải hoặc nhập video ở Bước 1.');return;}
 window.cineProject?.(current.id, current.name);
 if(mode==='download')return;
 draft=await api('/api/workspace/editorial/'+current.id);dirty=false;undoStack=[];redoStack=[];selection=draft.layers.length?0:-1;
 if(mode==='editor'){fillEditor();await loadImage();}
 if(mode==='publish')fillPublish();
}
$('project').onchange=()=>selectProject().catch(e=>notice(e.message,true));
action('refresh',async()=>{if(dirty)await saveDraft();current=null;await refreshProjects();});
action('probe',async()=>{const result=await api('/api/downloader/probe',{method:'POST',body:{raw_input:$('urls').value,max_items:200}});entries=(result.items||[]).map(x=>({...x,selected:true}));$('entries').replaceChildren();for(const item of entries){const l=node('label');const c=document.createElement('input');c.type='checkbox';c.checked=true;c.onchange=()=>item.selected=c.checked;l.append(c,document.createTextNode(item.title+' · '+(item.duration_sec||0)+'s'));$('entries').append(l);}notice('Tìm thấy '+entries.length+' video.');});
$('urls').oninput=()=>{entries=[];$('entries').replaceChildren();};
action('downloadStart',async()=>{const urls=entries.length?entries.filter(e=>e.selected).map(e=>e.url):$('urls').value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);const job=await api('/api/workspace/download',{method:'POST',body:{urls,quality:$('quality').value,fetch_subs:$('fetchSubs').checked,metadata_only:$('metadataOnly').checked,merge_episodes:$('mergeEpisodes').checked,auto_handoff:$('autoHandoff').checked,allow_duplicate:$('duplicateDownload').checked}});cineStorage.setItem('cw-download-'+job.id,'waiting');notice('Đã thêm vào hàng đợi tải.');await refreshJobs();});
function renderMergeOrder(){
 mergeSelection=mergeSelection.filter(id=>projectList.some(p=>p.id===id&&p.has_video));
 $('mergeOrder').replaceChildren();
 mergeSelection.forEach((id,index)=>{const row=node('div',undefined,'row');row.append(node('span',`${index+1}. ${projectList.find(p=>p.id===id).name}`));
 for(const [label,delta] of [['↑',-1],['↓',1]]){const b=button(label,()=>{const other=index+delta;[mergeSelection[index],mergeSelection[other]]=[mergeSelection[other],mergeSelection[index]];renderMergeOrder();});b.disabled=index+delta<0||index+delta>=mergeSelection.length;b.setAttribute('aria-label',label==='↑'?'Đưa video lên':'Đưa video xuống');row.append(b);}
 row.append(button('Bỏ',()=>{mergeSelection=mergeSelection.filter(x=>x!==id);renderMergeOrder();}));$('mergeOrder').append(row);});
 document.querySelectorAll('[data-merge-id]').forEach(c=>{c.checked=mergeSelection.includes(c.dataset.mergeId);});
 $('mergeSelected').disabled=mergeSelection.length<2;
 if(!mergeSelection.length)$('mergeOrder').append(node('p',T('dl.noMergeSelected'),'small'));
}
$('metadataOnly').onchange=()=>{if($('metadataOnly').checked)$('mergeEpisodes').checked=false;$('mergeEpisodes').disabled=$('metadataOnly').checked;};
action('clearMerge',()=>{mergeSelection=[];renderMergeOrder();});
action('mergeSelected',async()=>{if(mergeSelection.length<2)throw Error('Chọn ít nhất 2 video.');const job=await api('/api/workspace/merge',{method:'POST',body:{project_ids:mergeSelection,name:$('mergeName').value,auto_handoff:$('autoHandoff').checked}});cineStorage.setItem('cw-download-'+job.id,'waiting');notice('Đã thêm vào hàng đợi gộp.');await refreshJobs();});
action('saveCookie',async()=>{await api('/api/workspace/cookies',{method:'POST',body:{platform:$('cookiePlatform').value,content:$('cookie').value}});$('cookie').value='';notice('Đã lưu cookie.');});
$('localVideo').onchange=async()=>{try{const file=$('localVideo').files[0];if(!file)return;const form=new FormData();form.append('file',file);await api('/api/projects/upload-video',{method:'POST',body:form});await refreshProjects();notice('Đã nhập video.');}catch(e){notice(e.message,true);}};
function fillEditor(){
 draft.crop=draft.crop||{x:0,y:0,w:100,h:100};for(const [id,key] of [['cropX','x'],['cropY','y'],['cropW','w'],['cropH','h']])$(id).value=draft.crop[key];
 $('editTitle').value=draft.title;$('editDescription').value=draft.description;$('editHashtags').value=draft.hashtags;$('width').value=draft.width;$('height').value=draft.height;
 $('sourceText').textContent=(draft.source?.title||'')+'\n\n'+(draft.source?.description||'');$('revision').textContent=T('ed.rev')+' '+draft.revision+(draft.approved_revision===draft.revision?' · '+T('ed.approved'):' · '+T('ed.draft'));$('titleCount').textContent=draft.title.length+' '+T('ed.chars');renderLayers();
}
async function loadImage(){image=null;try{if(draft.original_image){const img=new Image();await new Promise((resolve,reject)=>{img.onload=resolve;img.onerror=()=>reject(Error('Không tải được ảnh gốc'));img.src=`/api/workspace/editorial/${current.id}/image/${draft.original_image}`;});image=img;}}finally{draw();}}
function capture(){undoStack.push(JSON.stringify(draft));if(undoStack.length>50)undoStack.shift();redoStack=[];}
function changed(){dirty=true;$('draftStatus').textContent='Chưa lưu';clearTimeout(autosaveTimer);autosaveTimer=setTimeout(()=>saveDraft().catch(e=>notice(e.message,true)),1500);draw();}
function editorValues(){return{revision:draft.revision,title:$('editTitle').value,description:$('editDescription').value,hashtags:$('editHashtags').value,width:Number($('width').value),height:Number($('height').value),layers:draft.layers,crop:draft.crop||{x:0,y:0,w:100,h:100}};}
async function saveDraft(){
 if(!draft||!current||!dirty)return;
 if(saving){await new Promise(r=>setTimeout(r,150));return saveDraft();}
 saving=true;const pid=current.id;const values=editorValues();const marker=JSON.stringify(values);
 try{const saved=await api('/api/workspace/editorial/'+pid,{method:'PUT',body:values});const now=JSON.stringify(editorValues());draft.revision=saved.revision;draft.approved_revision=null;if(marker===now){Object.assign(draft,saved);dirty=false;}$('revision').textContent='Bản '+draft.revision+' · Nháp';$('draftStatus').textContent=dirty?'Đang có thay đổi mới':'Đã lưu nháp';}finally{saving=false;}
 if(dirty){clearTimeout(autosaveTimer);autosaveTimer=setTimeout(()=>saveDraft().catch(e=>notice(e.message,true)),1500);}
}
for(const id of ['editTitle','editDescription','editHashtags','width','height'])$(id).oninput=()=>{if(!draft)return;draft.title=$('editTitle').value;draft.description=$('editDescription').value;draft.hashtags=$('editHashtags').value;draft.width=Math.max(320,Math.min(3840,Number($('width').value)||1280));draft.height=Math.max(180,Math.min(2160,Number($('height').value)||720));$('titleCount').textContent=draft.title.length+' ký tự';changed();};
action('saveDraft',saveDraft);
for(const [id,key] of [['cropX','x'],['cropY','y'],['cropW','w'],['cropH','h']]){$(id).onfocus=()=>{if(draft)capture();};$(id).oninput=()=>{if(!draft)return;draft.crop=draft.crop||{x:0,y:0,w:100,h:100};draft.crop[key]=Math.max(key==='x'||key==='y'?0:1,Math.min(key==='x'||key==='y'?99:100,Number($(id).value)||0));changed();};}
action('resetCrop',()=>{if(!draft)return;capture();draft.crop={x:0,y:0,w:100,h:100};fillEditor();changed();});
action('refreshSource',async()=>{if(!current)throw Error('Chọn dự án trước');await saveDraft();draft=await api('/api/workspace/editorial/'+current.id+'/refresh-source',{method:'POST'});fillEditor();await loadImage();notice('Đã cập nhật nội dung gốc.');});
action('translateText',async()=>{
 if(!draft)throw Error('Chọn dự án trước');const pid=current.id;const original={title:$('editTitle').value,description:$('editDescription').value,hashtags:$('editHashtags').value};
 const translated={};for(const [key,value] of Object.entries(original)){if(!value.trim()){translated[key]='';continue;}const out=await api('/api/workspace/translate',{method:'POST',body:{text:value,target:$('targetLanguage').value}});translated[key]=out.text;}
 if(current.id!==pid||JSON.stringify(original)!==JSON.stringify({title:$('editTitle').value,description:$('editDescription').value,hashtags:$('editHashtags').value}))throw Error('Nội dung đã đổi trong lúc dịch.');
 capture();Object.assign(draft,translated);fillEditor();changed();notice('Đã dịch xong. Kiểm tra trước khi duyệt.');
});
$('imageInput').onchange=async()=>{try{if(!current)throw Error('Chọn dự án trước');const file=$('imageInput').files[0];if(!file)return;await saveDraft();const form=new FormData();form.append('file',file);draft=await api('/api/workspace/editorial/'+current.id+'/image',{method:'POST',body:form});fillEditor();await loadImage();}catch(e){notice(e.message,true);}};
function draw(){
 if(!draft)return;const c=$('canvas');c.width=draft.width;c.height=draft.height;const ctx=c.getContext('2d');ctx.fillStyle='#000000';ctx.fillRect(0,0,c.width,c.height);
 if(image){const crop=draft.crop||{x:0,y:0,w:100,h:100};const sx=image.width*crop.x/100,sy=image.height*crop.y/100,sw=image.width*Math.min(crop.w,100-crop.x)/100,sh=image.height*Math.min(crop.h,100-crop.y)/100;const scale=Math.min(c.width/sw,c.height/sh),w=sw*scale,h=sh*scale;ctx.drawImage(image,sx,sy,sw,sh,(c.width-w)/2,(c.height-h)/2,w,h);}
 draft.layers.forEach((l,i)=>{const x=l.x*c.width/100,y=l.y*c.height/100,w=l.w*c.width/100,h=l.h*c.height/100;ctx.save();ctx.fillStyle=l.color||'#ffffff';if(l.type==='cover'){ctx.fillRect(x,y,w,h);}else{ctx.font=`bold ${l.size||64}px "${l.font||'Arial'}"`;ctx.textBaseline='top';ctx.lineJoin='round';ctx.strokeStyle=l.stroke||'#000000';ctx.lineWidth=Number(l.strokeWidth)||0;if(l.shadow){ctx.shadowColor='#000000';ctx.shadowBlur=6;ctx.shadowOffsetY=3;}const lines=[];for(const paragraph of (l.text||'').split('\n')){let line='';for(const word of paragraph.split(' ')){const test=line?line+' '+word:word;if(line&&ctx.measureText(test).width>w){lines.push(line);line=word;}else line=test;}lines.push(line);}lines.forEach((line,n)=>{if(ctx.lineWidth)ctx.strokeText(line,x,y+n*(l.size||64)*1.2,w);ctx.fillText(line,x,y+n*(l.size||64)*1.2,w);});}ctx.restore();if(i===selection){ctx.save();ctx.strokeStyle='#2680EB';ctx.lineWidth=2;ctx.setLineDash([8,5]);ctx.strokeRect(x,y,w,h);ctx.restore();}});
}
function renderLayers(){const select=$('layers');select.replaceChildren();draft.layers.forEach((l,i)=>{const o=node('option',`${i+1}. ${l.type==='cover'?'Vùng phủ':(l.text||'Chữ').slice(0,35)}`);o.value=i;select.append(o);});if(selection>=draft.layers.length)selection=draft.layers.length-1;select.value=String(selection);fillLayer();draw();}
function fillLayer(){const l=draft.layers[selection];$('layerControls').hidden=!l;if(!l)return;$('layerText').value=l.text||'';$('layerX').value=l.x;$('layerY').value=l.y;$('layerW').value=l.w;$('layerH').value=l.h;$('fontSize').value=l.size||64;$('fontFamily').value=l.font||'Arial';$('layerColor').value=l.color||'#ffffff';$('strokeColor').value=l.stroke||'#000000';$('strokeWidth').value=l.strokeWidth||0;$('shadow').checked=!!l.shadow;}
$('layers').onchange=()=>{selection=Number($('layers').value);fillLayer();draw();};
function addLayer(type,text='Chữ mới'){if(!draft)throw Error('Chọn dự án trước');capture();draft.layers.push({type,text:type==='text'?text:'',x:8,y:70,w:84,h:20,size:64,font:'Arial',color:type==='text'?'#ffffff':'#132033',stroke:'#000000',strokeWidth:3,shadow:true});selection=draft.layers.length-1;renderLayers();changed();}
action('addText',()=>addLayer('text'));action('addCover',()=>addLayer('cover'));
for(const id of ['layerText','layerX','layerY','layerW','layerH','fontSize','fontFamily','layerColor','strokeColor','strokeWidth','shadow']){$(id).onfocus=()=>{if(draft)capture();};$(id).oninput=()=>{const l=draft?.layers[selection];if(!l)return;const num=(v,fb)=>{const n=Number(v);return Number.isFinite(n)?n:fb;};Object.assign(l,{text:$('layerText').value,x:Math.max(0,Math.min(100,num($('layerX').value,l.x||0))),y:Math.max(0,Math.min(100,num($('layerY').value,l.y||0))),w:Math.max(1,Math.min(100,num($('layerW').value,l.w||10))),h:Math.max(1,Math.min(100,num($('layerH').value,l.h||10))),size:Math.max(8,Math.min(300,num($('fontSize').value,l.size||64))),font:$('fontFamily').value,color:$('layerColor').value,stroke:$('strokeColor').value,strokeWidth:Math.max(0,num($('strokeWidth').value,l.strokeWidth||0)),shadow:$('shadow').checked});changed();};}
action('deleteLayer',()=>{if(selection<0)return;capture();draft.layers.splice(selection,1);selection--;renderLayers();changed();});
action('translateLayer',async()=>{const l=draft?.layers[selection];if(!l?.text||!current)throw Error('Chọn lớp chữ');const pid=current.id;const previous=l.text;const r=await api('/api/workspace/translate',{method:'POST',body:{text:l.text,target:$('targetLanguage').value}});if(!current||current.id!==pid||l.text!==previous)throw Error('Lớp chữ hoặc dự án đã thay đổi');capture();l.text=r.text;fillLayer();changed();});
function restore(from,to){if(!draft||!from.length)return;to.push(JSON.stringify(draft));const revision=draft.revision;draft=JSON.parse(from.pop());draft.revision=revision;draft.approved_revision=null;selection=-1;fillEditor();changed();}
action('undo',()=>restore(undoStack,redoStack));action('redo',()=>restore(redoStack,undoStack));
let dragging=null;function point(event){const r=$('canvas').getBoundingClientRect();return{x:(event.clientX-r.left)*100/r.width,y:(event.clientY-r.top)*100/r.height};}
$('canvas').onpointerdown=e=>{if(!draft)return;const p=point(e);selection=draft.layers.findLastIndex(l=>p.x>=l.x&&p.x<=l.x+l.w&&p.y>=l.y&&p.y<=l.y+l.h);if(selection>=0){capture();const l=draft.layers[selection];dragging={x:p.x-l.x,y:p.y-l.y};$('canvas').setPointerCapture(e.pointerId);}renderLayers();};
$('canvas').onpointermove=e=>{if(!dragging)return;const p=point(e),l=draft.layers[selection];l.x=Math.max(0,Math.min(99,p.x-dragging.x));l.y=Math.max(0,Math.min(99,p.y-dragging.y));fillLayer();changed();};$('canvas').onpointerup=()=>dragging=null;$('canvas').onpointercancel=()=>dragging=null;
action('ocr',async()=>{if(!current)throw Error('Chọn dự án trước');const r=await api('/api/workspace/editorial/'+current.id+'/ocr',{method:'POST'});$('ocrResults').replaceChildren();for(const item of r.items){const row=node('div',undefined,'item');row.append(node('span',item.text+' · '+Math.round(item.confidence*100)+'%'),button('+ Lớp chữ',()=>addLayer('text',item.text)));$('ocrResults').append(row);}notice('Tìm thấy '+r.items.length+' vùng chữ.');});
function exportedImage(){const selected=selection;selection=-1;draw();const data=$('canvas').toDataURL('image/jpeg',.9);selection=selected;draw();return data;}
action('exportImage',()=>{if(!draft)throw Error('Chọn dự án');const a=document.createElement('a');a.href=exportedImage();a.download=current.id+'-thumbnail.jpg';a.click();});
action('approve',async()=>{if(!draft)throw Error('Chọn dự án');await saveDraft();if(dirty)throw Error('Đợi lưu xong rồi duyệt.');draft=await api('/api/workspace/editorial/'+current.id+'/approve',{method:'POST',body:{revision:draft.revision,image:exportedImage()}});fillEditor();notice('Đã duyệt bản '+draft.revision+'.');});
function fillPublish(){
 $('publishTitle').value=draft.title;$('publishDescription').value=draft.description;$('publishHashtags').value=draft.hashtags;
 $('readiness').replaceChildren(node('span',current.has_video||current.exports.length?T('pub.hasVideo'):T('pub.noVideo'),'badge'),node('span',draft.approved_revision!==null?T('ed.approved'):T('pub.notApproved'),'badge'));
 $('exportSelect').replaceChildren();for(const e of current.exports){const o=node('option',e.kind+' · '+e.filename);o.value=e.id;$('exportSelect').append(o);}if(current.has_video){const o=node('option',T('pub.sourceVideo'));o.value='source';$('exportSelect').append(o);}
 const saved=cineStorage.getItem('cw-publish-'+current.id+'-'+$('platform').value);if(saved){try{const p=JSON.parse(saved);for(const [id,key] of [['publishTitle','title'],['publishDescription','description'],['publishHashtags','hashtags'],['privacy','privacy'],['publishAt','publishAt']])if(p[key]!==undefined)$(id).value=p[key];}catch{}}
 $('thumbnailPreview').hidden=!draft.thumbnail;if(draft.thumbnail)$('thumbnailPreview').src=`/api/workspace/editorial/${current.id}/image/${draft.thumbnail}`;previewVideo();
}
function previewVideo(){if(!current)return;const selected=$('exportSelect').value;if(selected)$('videoPreview').src='/api/workspace/video/'+encodeURIComponent(current.id)+'/'+encodeURIComponent(selected);else{$('videoPreview').removeAttribute('src');$('videoPreview').load();}}
$('exportSelect').onchange=previewVideo;
$('platform').onchange=()=>{$('youtubeOptions').hidden=$('platform').value!=='youtube';$('facebookNote').hidden=$('platform').value!=='facebook';if(draft)fillPublish();};
function publishValues(){if(!current||!draft)throw Error('Chọn dự án trước');return{project_id:current.id,revision:draft.revision,export_id:$('exportSelect').value,platform:$('platform').value,title:$('publishTitle').value,description:$('publishDescription').value,hashtags:$('publishHashtags').value,privacy:$('privacy').value,made_for_kids:$('madeForKids').checked,publish_at:$('publishAt').value?new Date($('publishAt').value).toISOString():'',allow_duplicate:$('duplicatePublish').checked};}
action('savePublishDraft',()=>{const p=publishValues();cineStorage.setItem('cw-publish-'+current.id+'-'+p.platform,JSON.stringify({...p,publishAt:$('publishAt').value}));notice('Đã lưu cấu hình đăng.');});
action('checkPublish',async()=>{const r=await api('/api/workspace/publish/check',{method:'POST',body:publishValues()});notice(`Hợp lệ · ${r.duration_seconds.toFixed(1)}s · ${r.size_mb} MB. Sẵn sàng đăng.`);});
action('publishStart',async()=>{const p=publishValues();await api('/api/workspace/publish/check',{method:'POST',body:p});if(!confirm(`Đăng lên ${p.platform==='youtube'?'YouTube ('+p.privacy+')':'Facebook Page'}?\n\n${p.title}\n${p.publish_at?'Lịch đăng: '+$('publishAt').value:'Đăng ngay'}`))return;await api('/api/workspace/publish',{method:'POST',body:p});notice('Đã thêm vào hàng đợi đăng.');await refreshJobs();});
async function refreshConnections(){const r=await api('/api/workspace/connections');$('accountStatus').textContent=`YouTube: ${r.youtube_connected?'Đã kết nối':r.youtube_configured?'Chờ đăng nhập':'Chưa cấu hình'}\nFacebook: ${r.facebook_connected?r.facebook_page:'Chưa kết nối'}${r.auth.status==='waiting'?'\nĐang chờ đăng nhập trình duyệt…':''}${r.auth.error?'\n'+r.auth.error:''}`;}
$('oauthFile').onchange=async()=>{try{const file=$('oauthFile').files[0];if(!file)return;await api('/api/workspace/connections/youtube/config',{method:'POST',body:JSON.parse(await file.text())});$('oauthFile').value='';await refreshConnections();notice('Đã lưu OAuth. Bấm Đăng nhập để kết nối.');}catch(e){notice(e.message,true);}};
action('youtubeLogin',async()=>{const r=await api('/api/workspace/connections/youtube/login',{method:'POST'});cineOpen(r.url,'_blank');await refreshConnections();});
action('youtubeDisconnect',async()=>{await api('/api/workspace/connections/youtube/disconnect',{method:'POST'});await refreshConnections();});
action('facebookConnect',async()=>{await api('/api/workspace/connections/facebook',{method:'POST',body:{page_id:$('pageId').value,token:$('pageToken').value,version:$('graphVersion').value}});$('pageToken').value='';await refreshConnections();});
action('facebookDisconnect',async()=>{await api('/api/workspace/connections/facebook/disconnect',{method:'POST'});await refreshConnections();});
const expandedJobs=new Set();
function jobEpisodes(job){
 const episodes=job.episodes;
 const details=episodeList(episodes.map(e=>(e.done?'✓ ':e.error?'Lỗi · ':'Chờ · ')+e.url));
 details.open=expandedJobs.has(job.id);
 details.ontoggle=()=>{if(details.isConnected){if(details.open)expandedJobs.add(job.id);else expandedJobs.delete(job.id);}};
 const editable=['partial','failed','interrupted','cancelled'].includes(job.status)&&!job.project_ids.length;
 if(editable)Array.from(details.querySelectorAll('li')).forEach((line,i)=>{
   for(const [label,delta] of [['↑',-1],['↓',1]]){
     const other=i+delta;
     if(other<0||other>=episodes.length)continue;
     line.append(button(label,async()=>{
       const urls=episodes.map(e=>e.url);
       [urls[i],urls[other]]=[urls[other],urls[i]];
       await api('/api/workspace/jobs/'+job.id+'/episode-order',{method:'POST',body:{urls}});
       await refreshJobs();
     }));
   }
   if(!episodes[i].done)line.append(button('Tải riêng tập này',async()=>{
     await api('/api/workspace/jobs/'+job.id+'/retry?episode='+encodeURIComponent(episodes[i].url),{method:'POST'});
     await refreshJobs();
   }));
 });
 return details;
}
let lastJobSignature='',refreshJobsInFlight=false;
async function refreshJobs(){
 if(refreshJobsInFlight)return;
 refreshJobsInFlight=true;
 try{
 const jobs=await api('/api/workspace/jobs');$('connection').textContent=T('ws.connected');$('jobs').replaceChildren();
 const visibleJobs=jobs.filter(j=>mode!=='publish'||j.kind==='publish');
 for(const j of visibleJobs){const row=node('div',undefined,'job');const title=(j.kind==='download'?'Tải video':j.kind==='merge'?'Gộp video':'Đăng '+j.platform)+' · '+j.status;row.append(node('strong',title));if(j.detail)row.append(node('p',j.detail,'small'));if(j.error&&j.error!==j.detail)row.append(node('p',j.error));const progress=document.createElement('progress');progress.max=100;progress.value=j.percent;row.append(progress);const controls=node('div',undefined,'row');if(['queued','running'].includes(j.status))controls.append(button('Dừng',async()=>{await api('/api/workspace/jobs/'+j.id+'/cancel',{method:'POST'});await refreshJobs();}));if(['partial','failed','interrupted','cancelled'].includes(j.status))controls.append(button('Thử lại',async()=>{await api('/api/workspace/jobs/'+j.id+'/retry',{method:'POST'});await refreshJobs();}));if(j.grouped){
   const done=j.episodes.filter(e=>e.done).length;
   row.append(node('strong', 'Video gộp · '+done+'/'+j.episodes.length+' tập'),jobEpisodes(j));
 }
 if(j.partial_bytes>0)controls.append(button('Xóa phần tải dở ('+Math.ceil(j.partial_bytes/1024)+' KB)',async()=>{
   await api('/api/workspace/jobs/'+j.id+'/clear-partial',{method:'POST'});
   await refreshJobs();
 }));
 for(const pid of j.project_ids||[]){controls.append(button('2 · '+pid,()=>openView('translate',pid)),button('3 · Biên tập',()=>openView('editor',pid)));}if(j.result?.url){const a=node('a','Mở video trên nền tảng');a.href=j.result.url;a.target='_blank';a.rel='noopener';controls.append(a);}row.append(controls);for(const w of j.warnings||[])row.append(node('p',w,'small'));$('jobs').append(row);}
 if(!visibleJobs.length)$('jobs').append(node('p',T('ws.noJobs')));
 for(const j of jobs){if(mode==='download' && ['download','merge'].includes(j.kind) && j.auto_handoff && ['completed','partial'].includes(j.status) && j.project_ids?.length && cineStorage.getItem('cw-download-'+j.id)==='waiting'){cineStorage.setItem('cw-download-'+j.id,'opened');await refreshProjects();const first=projectList.find(p=>p.id===j.project_ids[0]);if(first?.has_video)openView('translate',first.id);if(!j.grouped&&j.kind!=='merge')openView('editor',j.project_ids[0]);}}
 const signature=jobs.map(j=>j.id+j.status+(j.project_ids||[]).join()).join();if(signature!==lastJobSignature){lastJobSignature=signature;if(mode==='download')await refreshProjects();}
 }finally{refreshJobsInFlight=false;}
}
action('refreshJobs',refreshJobs);
action('syncKnowledge',async()=>{$('gateStatus').textContent='Đang tải…';await api('/api/knowledge/pull',{method:'POST',body:{}});const stats=await api('/api/knowledge/stats');if(stats.total_entries>0){$('gate').close();$('gateStatus').textContent='';}else throw Error('Kho dữ liệu vẫn trống');});
$('gate').addEventListener('cancel',e=>e.preventDefault());
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
const _timers=[];
window.cineOnDispose?.(()=>{for(const t of _timers)clearInterval(t);_timers.length=0;});
(async()=>{try{const stats=await api('/api/knowledge/stats');if(!(stats.total_entries>0))$('gate').showModal();await refreshProjects();await refreshJobs();if(mode==='publish')await refreshConnections();_timers.push(setInterval(()=>refreshJobs().catch(()=>{$('connection').textContent='Mất kết nối máy chủ';}),4000));if(mode==='publish')_timers.push(setInterval(()=>refreshConnections().catch(()=>{}),5000));}catch(e){notice(e.message,true);$('connection').textContent='Cần kiểm tra kết nối';}})();

window.cinePrepareClose = saveDraft;
window.cineExpose?.({get current(){return current;},get draft(){return draft;},get entries(){return entries;},get timeline(){return draft?.layers;},get undoStack(){return undoStack;},get mergeSelection(){return mergeSelection;}});
