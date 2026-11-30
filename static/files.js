"use strict";

window.fileState={tree:[],selectedPaths:new Set(),selectedTask:null,taskMatches:[],requests:[],associatedFiles:[],uploadRequests:[],uploadDetail:null,activeUses:[],activity:"request",uploadActivity:"pending"};
let fileTaskSearchGeneration=0,fileLoading=false;

function fileSelectionState(){
  const ready=Boolean(fileState.selectedTask&&fileState.selectedPaths.size);
  $("#associate-files").disabled=!ready;$("#request-files").disabled=!ready;
  $("#file-catalog-note").textContent=`${fileState.selectedPaths.size} archivo(s) seleccionado(s)${fileState.selectedTask?` para ${fileState.selectedTask.code}`:""}.`;
}

function fileNodeMatches(node,needle){
  if(!needle)return true;
  return node.name.toLocaleLowerCase("es-CO").includes(needle)||node.path.toLocaleLowerCase("es-CO").includes(needle)||node.children.some(child=>fileNodeMatches(child,needle));
}

function renderFileNodes(nodes,needle=""){
  return nodes.filter(node=>fileNodeMatches(node,needle)).map(node=>{
    if(node.type==="folder")return `<details ${needle?'open':''}><summary>▸ ${escapeHtml(node.name)} </summary>${renderFileNodes(node.children,needle)}</details>`;
    const occupied=node.availability!=="available",checked=fileState.selectedPaths.has(node.path);
    const detail=node.occupation?`${node.occupation.assignee||""} · ${node.occupation.task_code||""}`:"";
    const upload=node.upload_classification==="night"?'<em class="night-classification">🌙 Solo subida nocturna</em>':'<em class="day-classification">☀ Subida diurna</em>';
    return `<label class="file-row"><input type="checkbox" data-file-path="${escapeHtml(node.path)}" ${checked?'checked':''} ${occupied?'disabled':''}><span title="${escapeHtml(node.path)}">${escapeHtml(node.name)}<small>${escapeHtml(node.path)}</small>${upload}</span><span class="file-status ${node.availability}">${node.availability==="available"?'Disponible':node.availability==="pending"?'Pendiente':'En uso'}${detail?`<em>${escapeHtml(detail)}</em>`:''}</span></label>`;
  }).join("");
}

function renderFileTree(){
  const needle=$("#file-search").value.trim().toLocaleLowerCase("es-CO");
  $("#file-tree").innerHTML=renderFileNodes(fileState.tree,needle)||'<p class="muted-note">No hay archivos que coincidan.</p>';
  fileSelectionState();
}

function setSelectedFileTask(task){
  if((fileState.selectedTask?.id||null)!==(task?.id||null))fileState.selectedPaths.clear();
  fileState.selectedTask=task||null;
  $("#file-task-search").hidden=Boolean(task);$("#file-task-results").innerHTML="";
  $("#file-selected-task").hidden=!task;
  $("#file-selected-task").innerHTML=task?`<b>${escapeHtml(task.code)}</b> · ${escapeHtml(task.name)}<button type="button" data-clear-file-task>✕</button>`:"";
  fileSelectionState();
  loadUploadTaskFiles();
}

async function loadFileCatalog(force=false){
  try{const data=await api(`/api/files/catalog${force?'?refresh=1':''}`);fileState.tree=data.tree;renderFileTree();}
  catch(error){$("#file-tree").innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;$("#file-catalog-note").textContent="No fue posible cargar el catálogo externo.";}
}

function requestStatusText(status){return status==="approved"?"Aprobada":status==="rejected"?"Rechazada":status==="cancelled"?"Cancelada":"Pendiente";}
function renderFileRequests(){
  const userId=window.authState?.user?.id,needle=$("#file-request-search").value.trim().toLocaleLowerCase("es-CO"),responsible=$("#file-request-responsible").value;
  const requests=fileState.requests.filter(request=>(fileState.activity==="pending"?request.status==="pending":request.status!=="pending")&&(!needle||[request.task_code,request.task_name].some(value=>String(value||"").toLocaleLowerCase("es-CO").includes(needle)))&&(!responsible||request.responsible===responsible));
  $("#file-requests-title").textContent=fileState.activity==="pending"?"Solicitudes pendientes de disponibilidad":"Historial de disponibilidad";
  $("#file-requests").innerHTML=requests.length?requests.map(request=>{
    const responses=new Map(request.responses.map(item=>[item.user_id,item]));
    const canRespond=request.status==="pending"&&request.required_users.some(item=>item.id===userId)&&!responses.has(userId);
    const participants=request.required_users.map(item=>{const response=responses.get(item.id);return `<span>${escapeHtml(item.username)} · ${response?(response.decision==="approved"?'Aprobó':'Rechazó'):'Pendiente'}</span>`;}).join("");
    const automatic=request.approval_mode==="exception"?`<p>Aprobación por excepción: no respondió ${escapeHtml(request.auto_approval?.absent_username||"")} después de ${Math.floor((request.auto_approval?.elapsed_seconds||0)/60)} minutos.</p>`:"";
    return `<article class="file-request" data-file-request="${request.id}"><header><h4>#${request.id} · ${escapeHtml(request.task_code)} <span>${escapeHtml(request.task_name||"")}</span></h4><span class="request-status ${request.status}">${requestStatusText(request.status)}</span></header><small>${escapeHtml(request.responsible)} · Solicitó ${escapeHtml(request.requester)} · ${escapeHtml(new Date(request.created_at).toLocaleString('es-CO'))}</small><details class="request-files-detail"><summary>${request.files.length} archivo(s) asociado(s)</summary><div>${request.files.map(file=>`<span>${escapeHtml(file.path)}</span>`).join('')}</div></details><div class="request-responses">${participants||'<span>Sin otros participantes requeridos</span>'}</div>${automatic}${canRespond?`<div class="request-actions"><button class="btn btn-light" data-file-decision="approved">Aprobar</button><input class="form-control" data-rejection-reason placeholder="Motivo del rechazo"><button class="btn btn-light" data-file-decision="rejected">Rechazar</button></div>`:''}</article>`;
  }).join(""):`<p class="muted-note">No hay solicitudes ${fileState.activity==="pending"?'pendientes':'en el historial'}.</p>`;
}

async function loadFileRequests(){
  try{const data=await api("/api/file-requests");fileState.requests=data.requests;const people=[...new Set(data.requests.map(item=>item.responsible).filter(Boolean))].sort(),select=$("#file-request-responsible"),current=select.value;select.replaceChildren(new Option("Todas las personas",""),...people.map(person=>new Option(person,person)));select.value=people.includes(current)?current:"";renderFileRequests();const badge=$("#file-notification-count");badge.hidden=!data.notifications;badge.textContent=data.notifications||"";}
  catch(error){$("#file-requests").innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;}
}
window.loadFileNotifications=loadFileRequests;

async function loadFileStats(){
  try{const data=await api("/api/file-stats");$("#file-stats").innerHTML=`<div class="quality-table-wrap"><table class="files-table"><thead><tr><th>Usuario</th><th>Recibidas</th><th>Aprobadas</th><th>Rechazadas</th><th>Sin responder</th><th>Excepciones</th><th>Promedio respuesta</th></tr></thead><tbody>${data.users.map(item=>`<tr><td>${escapeHtml(item.username)}</td><td>${item.received}</td><td>${item.approved}</td><td>${item.rejected}</td><td>${item.unanswered}</td><td>${item.auto_absent}</td><td>${item.average_response_seconds?Math.round(item.average_response_seconds/60)+' min':'—'}</td></tr>`).join("")}</tbody></table></div>`;}
  catch(error){$("#file-stats").innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;}
}

function renderActiveUses(){
  $("#active-file-uses").innerHTML=fileState.activeUses.length?fileState.activeUses.map(use=>`<article class="active-file-use" data-active-use="${use.task.id}"><header><span><b>${escapeHtml(use.task.code)}</b> · ${escapeHtml(use.task.name)}</span><button type="button" class="btn btn-light" data-select-active-task="${use.task.id}">Seleccionar tarea</button></header><small>${escapeHtml(use.task.assignee)} · ${escapeHtml(use.task.status)}</small><details class="request-files-detail"><summary>${use.files.length} archivo(s) en uso</summary><div>${use.files.map(file=>`<span title="${escapeHtml(file.path)}">${escapeHtml(file.path)}</span>`).join('')}</div></details></article>`).join(""):'<p class="muted-note">No tienes usos de archivos activos.</p>';
}

async function loadActiveUses(){
  try{const data=await api("/api/file-uses");fileState.activeUses=data.uses;renderActiveUses();}
  catch(error){$("#active-file-uses").innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;}
}

function setFileActivity(activity){
  fileState.activity=["request","pending","history","active"].includes(activity)?activity:"request";
  document.querySelectorAll("[data-file-activity]").forEach(button=>button.classList.toggle("selected",button.dataset.fileActivity===fileState.activity));
  $("#file-request-create-panel").hidden=fileState.activity!=="request";$("#file-requests-panel").hidden=!(["pending","history"].includes(fileState.activity));$("#active-file-uses-panel").hidden=fileState.activity!=="active";
  if(["pending","history"].includes(fileState.activity))renderFileRequests();else if(fileState.activity==="active")renderActiveUses();
  loadUploadTaskFiles();
}

async function loadUploadTaskFiles(){
  const panel=$("#upload-request-create"),task=fileState.selectedTask;fileState.associatedFiles=[];
  if(!task||fileState.activity!=="request"){panel.hidden=true;return;}
  panel.hidden=false;
  if(String(task.status).toLocaleLowerCase("es-CO")!=="por subir"){$("#upload-request-task-note").textContent=`${task.code} está en ${task.status}. La solicitud se habilita cuando pase a Por subir.`;$("#upload-request-form").hidden=true;return;}
  $("#upload-request-form").hidden=false;$("#upload-request-task-note").textContent=`${task.code} · ${task.name}. Selecciona archivos aprobados y actualmente ocupados por esta tarea.`;
  try{const data=await api(`/api/task-files?task_id=${task.id}`);if(fileState.selectedTask?.id!==task.id)return;fileState.associatedFiles=data.files;const usable=data.files.filter(file=>file.availability==="in_use");$("#upload-associated-files").innerHTML=usable.length?usable.map(file=>`<label class="upload-associated-file"><input type="checkbox" value="${escapeHtml(file.path)}"><span><b>${escapeHtml(file.name)}</b><small>${escapeHtml(file.path)}</small></span></label>`).join(""):'<p class="muted-note">La tarea no tiene archivos aprobados y en uso.</p>';}
  catch(error){$("#upload-associated-files").innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;}
}

function renderUploadRequests(){
  const text=$("#upload-filter-task").value.trim().toLocaleLowerCase("es-CO"),responsible=$("#upload-filter-responsible").value,classification=$("#upload-filter-classification").value;
  const filtered=fileState.uploadRequests.filter(item=>(fileState.uploadActivity==="pending"?item.status==="pending":item.status!=="pending")&&(!text||[item.task_code,item.task_name].some(value=>String(value||"").toLocaleLowerCase("es-CO").includes(text)))&&(!responsible||item.responsible===responsible)&&(!classification||item.classification===classification));
  $("#upload-requests-title").textContent=fileState.uploadActivity==="pending"?"Solicitudes pendientes de subida":"Historial de subidas";
  const card=item=>`<article class="upload-card" data-upload-request="${item.id}"><header><b>#${item.id} · ${escapeHtml(item.task_code)}</b><span class="upload-classification ${item.classification}">${item.classification==="night"?'Nocturna':'Diurna'}</span></header><strong>${escapeHtml(item.task_name||"")}</strong><p>${escapeHtml(item.responsible)} · ${item.files.length} archivo(s) · ${item.status==='uploaded'?'Subida confirmada':'Pendiente'}</p><small>${escapeHtml(new Date(item.created_at).toLocaleString('es-CO'))}${item.has_sql_text||item.sql_attachment?' · Incluye SQL':''}</small></article>`;
  const day=filtered.filter(item=>item.classification==="day"),night=filtered.filter(item=>item.classification==="night");
  $(".upload-request-columns").hidden=fileState.uploadActivity==="history";$("#upload-history-list").hidden=fileState.uploadActivity!=="history";
  if(fileState.uploadActivity==="history")$("#upload-history-list").innerHTML=filtered.length?filtered.map(card).join(""):'<p class="muted-note">No hay solicitudes en el historial.</p>';
  else{$("#day-upload-requests").innerHTML=day.length?day.map(card).join(""):'<p class="muted-note">No hay solicitudes diurnas.</p>';$("#night-upload-requests").innerHTML=night.length?night.map(card).join(""):'<p class="muted-note">No hay solicitudes nocturnas.</p>';}
}

async function loadUploadRequests(){
  try{const data=await api(`/api/upload-requests?view=${fileState.uploadActivity}`);fileState.uploadRequests=data.requests;const people=[...new Set(data.requests.map(item=>item.responsible).filter(Boolean))].sort();const select=$("#upload-filter-responsible"),current=select.value;select.replaceChildren(new Option("Todos los responsables",""),...people.map(person=>new Option(person,person)));select.value=people.includes(current)?current:"";renderUploadRequests();}
  catch(error){$("#day-upload-requests").innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;$("#night-upload-requests").innerHTML="";$("#upload-history-list").innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;}
}

async function setUploadActivity(activity){
  fileState.uploadActivity=activity==="history"?"history":"pending";
  document.querySelectorAll("[data-upload-view]").forEach(button=>button.classList.toggle("selected",button.dataset.uploadView===fileState.uploadActivity));
  await loadUploadRequests();
}

window.focusFileNotification=async function(){
  let target;try{target=JSON.parse(sessionStorage.getItem("antijiraNotificationTarget")||"null");}catch{return;}
  if(!target)return;const selector=target.type==="upload_request"?`[data-upload-request="${Number(target.id)}"]`:`[data-file-request="${Number(target.id)}"]`;if(target.type!=="upload_request"&&!(["pending","history"].includes(fileState.activity)))setFileActivity("pending");let element=document.querySelector(selector);if(!element&&target.type==="upload_request"&&fileState.uploadActivity==="pending"){await setUploadActivity("history");element=document.querySelector(selector);}else if(!element&&target.type!=="upload_request"&&fileState.activity==="pending"){setFileActivity("history");element=document.querySelector(selector);}if(!element)return;
  sessionStorage.removeItem("antijiraNotificationTarget");element.scrollIntoView({behavior:"smooth",block:"center"});element.classList.add("notification-focus");setTimeout(()=>element.classList.remove("notification-focus"),4000);if(target.type==="upload_request")element.click();
};

window.loadFileModule=async function(force=false){
  if(!state.config||fileLoading)return;fileLoading=true;
  try{await Promise.all([loadFileCatalog(force),loadFileRequests(),loadFileStats(),loadUploadRequests(),loadActiveUses()]);setFileActivity(fileState.activity);await window.focusFileNotification();}finally{fileLoading=false;}
};

$("#file-search").addEventListener("input",renderFileTree);
$("#file-tree").addEventListener("change",event=>{const input=event.target.closest("[data-file-path]");if(!input)return;if(input.checked)fileState.selectedPaths.add(input.dataset.filePath);else fileState.selectedPaths.delete(input.dataset.filePath);fileSelectionState();});
$("#file-task-search").addEventListener("input",async event=>{
  const query=event.target.value.trim(),results=$("#file-task-results"),generation=++fileTaskSearchGeneration;if(query.length<2){results.innerHTML="";return;}
  try{const data=await api(`/api/tasks/search?q=${encodeURIComponent(query)}`);if(generation!==fileTaskSearchGeneration)return;fileState.taskMatches=data.tasks;results.innerHTML=data.tasks.length?data.tasks.map(task=>`<button type="button" data-file-task="${task.id}"><b>${escapeHtml(task.code)}</b><span>${escapeHtml(task.name)}</span><small>${escapeHtml(task.assignee)} · ${escapeHtml(task.status)}</small></button>`).join(""):'<p>Sin tareas coincidentes.</p>';}
  catch(error){results.innerHTML=`<p>${escapeHtml(error.message)}</p>`;}
});
$("#file-task-results").addEventListener("click",event=>{const button=event.target.closest("[data-file-task]");if(button)setSelectedFileTask(fileState.taskMatches.find(task=>task.id===Number(button.dataset.fileTask)));});
$("#file-selected-task").addEventListener("click",event=>{if(event.target.closest("[data-clear-file-task]")){setSelectedFileTask(null);$("#file-task-search").value="";}});
document.querySelector(".file-activity-tabs").addEventListener("click",event=>{const button=event.target.closest("[data-file-activity]");if(button)setFileActivity(button.dataset.fileActivity);});
document.querySelector(".upload-view-tabs").addEventListener("click",event=>{const button=event.target.closest("[data-upload-view]");if(button)setUploadActivity(button.dataset.uploadView);});
$("#active-file-uses").addEventListener("click",event=>{const button=event.target.closest("[data-select-active-task]");if(!button)return;const use=fileState.activeUses.find(item=>item.task.id===Number(button.dataset.selectActiveTask));if(use){setSelectedFileTask(use.task);setFileActivity("request");document.querySelector("#files-view").scrollIntoView({behavior:"smooth",block:"start"});}});
[$("#file-request-search"),$("#file-request-responsible")].forEach(control=>control.addEventListener(control.tagName==="INPUT"?"input":"change",renderFileRequests));

$("#upload-request-form").addEventListener("submit",async event=>{
  event.preventDefault();const button=event.submitter,message=$("#upload-request-message"),paths=[...document.querySelectorAll('#upload-associated-files input:checked')].map(input=>input.value);if(!fileState.selectedTask||!paths.length){message.textContent="Selecciona al menos un archivo aprobado.";return;}
  button.disabled=true;message.textContent="Creando solicitud…";
  try{const file=$("#upload-sql-file").files[0];let sqlAttachment=null;if(file){if(!file.name.toLocaleLowerCase("es-CO").endsWith('.sql')||file.size>512*1024)throw new Error("El adjunto debe ser .sql y no superar 512 KB.");sqlAttachment={name:file.name,content:await file.text()};}await api("/api/upload-requests",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify({task_id:fileState.selectedTask.id,paths,comments:$("#upload-comments").value,sql_text:$("#upload-sql-text").value,sql_attachment:sqlAttachment})});event.target.reset();message.textContent="Solicitud de subida creada.";await setUploadActivity("pending");}
  catch(error){message.textContent=error.message;}finally{button.disabled=false;}
});

["#upload-filter-task","#upload-filter-responsible","#upload-filter-classification"].forEach(selector=>$(selector).addEventListener(selector==="#upload-filter-task"?"input":"change",renderUploadRequests));
$("#upload-requests-refresh").addEventListener("click",loadUploadRequests);
async function openUploadRequest(requestId){
  try{
    const data=await api(`/api/upload-requests/${requestId}`),item=data.request;let transfer=null,transferError="";
    try{const generated=await api(`/api/upload-requests/${requestId}/transfer-command`,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:"{}"});transfer=generated.transfer;}catch(error){transferError=error.message;}
    fileState.uploadDetail={...item,transfer};$("#upload-request-detail-title").textContent=`#${item.id} · ${item.task_code}`;
    const sqlBlocks=[item.sql_text?`<div class="sql-view"><button type="button" class="btn btn-light" data-copy-upload-sql="text">Copiar SQL</button><pre>${escapeHtml(item.sql_text)}</pre></div>`:'',item.sql_attachment?`<h3>Adjunto ${escapeHtml(item.sql_attachment.name)} · ${item.sql_attachment.size} bytes</h3><div class="sql-view"><button type="button" class="btn btn-light" data-copy-upload-sql="attachment">Copiar adjunto</button><pre>${escapeHtml(item.sql_attachment.content)}</pre></div>`:''].join('');
    const commandBlock=transfer?`<div class="transfer-command-view"><button type="button" class="btn btn-light transfer-copy-small" data-copy-transfer>Copiar</button><pre>${escapeHtml(transfer.command)}</pre><small>${transfer.file_count} archivo(s)</small></div>`:`<p class="muted-note">${escapeHtml(transferError||'No fue posible generar el comando.')}</p>`;
    const confirmation=item.confirmed_at?`<p class="upload-confirmed">Confirmó ${escapeHtml(item.confirmed_by)} · ${escapeHtml(new Date(item.confirmed_at).toLocaleString('es-CO'))}</p>`:item.status==='pending'&&window.authState?.user?.role==='admin'?'<button type="button" class="btn btn-primary" data-confirm-upload>Confirmar que la subida fue ejecutada</button>':'<p class="muted-note">La confirmación está pendiente de un administrador.</p>';
    $("#upload-request-detail").innerHTML=`<p><b>${item.classification==='night'?'🌙 Subida nocturna':'☀ Subida diurna'}</b> · ${item.status==='uploaded'?'Subida confirmada':'Pendiente'} · ${escapeHtml(item.responsible)}</p><p>${escapeHtml(item.comments||'Sin comentarios')}</p><div class="upload-detail-files">${item.files.map(file=>`<div>${escapeHtml(file.path)}</div>`).join('')}</div><section class="transfer-command"><h3>Transferencia SCP</h3><p class="muted-note">Comando generado automáticamente. Antijira no ejecutará la transferencia.</p>${commandBlock}</section>${sqlBlocks||'<p class="muted-note">Sin SQL asociado.</p>'}<div class="upload-history">${item.history.map(entry=>`<p>${escapeHtml(entry.event)} · ${escapeHtml(entry.actor)} · ${escapeHtml(new Date(entry.at).toLocaleString('es-CO'))}</p>`).join('')}</div><section class="upload-confirmation">${confirmation}</section>`;
    $("#upload-request-dialog").showModal();
  }catch(error){notice(error.message,"danger");}
}
$("#upload-requests-panel").addEventListener("click",event=>{const card=event.target.closest("[data-upload-request]");if(card)openUploadRequest(Number(card.dataset.uploadRequest));});
$("#close-upload-request").addEventListener("click",()=>$("#upload-request-dialog").close());
$("#upload-request-detail").addEventListener("click",async event=>{
  const confirm=event.target.closest("[data-confirm-upload]");
  if(confirm){confirm.disabled=true;confirm.textContent="Confirmando…";try{await api(`/api/upload-requests/${fileState.uploadDetail.id}/confirm`,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:"{}"});$("#upload-request-dialog").close();await Promise.all([loadUploadRequests(),loadFileCatalog(),refresh(true)]);notice("Subida confirmada. La tarea pasó a Subida.","success");}catch(error){confirm.disabled=false;confirm.textContent="Confirmar que la subida fue ejecutada";notice(error.message,"danger");}return;}
  const transferCopy=event.target.closest("[data-copy-transfer]");
  if(transferCopy){try{await navigator.clipboard.writeText(fileState.uploadDetail.transfer?.command||"");transferCopy.textContent="Copiado";}catch{notice("No fue posible copiar al portapapeles.","warning");}return;}
  const button=event.target.closest("[data-copy-upload-sql]");if(!button)return;const item=fileState.uploadDetail,text=button.dataset.copyUploadSql==="attachment"?item.sql_attachment?.content:item.sql_text;try{await navigator.clipboard.writeText(text||"");button.textContent="Copiado";}catch{notice("No fue posible copiar al portapapeles.","warning");}
});

async function submitFiles(path){
  if(!fileState.selectedTask||!fileState.selectedPaths.size)return;
  const payload={task_id:fileState.selectedTask.id,paths:[...fileState.selectedPaths]};
  try{await api(path,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify(payload)});notice(path.endsWith("associate")?"Archivos asociados a la tarea.":"Solicitud de disponibilidad creada.","success");fileState.selectedPaths.clear();await loadFileModule();}
  catch(error){notice(error.message,"danger");}
}
$("#associate-files").addEventListener("click",()=>submitFiles("/api/files/associate"));
$("#request-files").addEventListener("click",()=>submitFiles("/api/file-requests"));
$("#files-refresh").addEventListener("click",()=>loadFileModule(true));
$("#file-requests").addEventListener("click",async event=>{
  const button=event.target.closest("[data-file-decision]");if(!button)return;const article=button.closest("[data-file-request]");const decision=button.dataset.fileDecision,reason=article.querySelector("[data-rejection-reason]")?.value||"";
  try{await api(`/api/file-requests/${article.dataset.fileRequest}/respond`,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify({decision,reason})});await Promise.all([loadFileRequests(),loadFileCatalog(),loadFileStats()]);notice("Respuesta registrada.","success");}catch(error){notice(error.message,"danger");}
});

setInterval(()=>{if(!state.config||document.hidden)return;if(state.view==="files")loadFileRequests().then(loadFileCatalog);else loadFileRequests();},30000);
