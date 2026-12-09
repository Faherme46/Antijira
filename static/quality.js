"use strict";

window.qualityState={data:null};
let relationSearchGeneration=0;

function relationTaskOpen(task){
  if(!task)return;
  let index=state.tasks.findIndex(item=>item.id===task.id);
  if(index<0){state.tasks.push(task);index=state.tasks.length-1;}else state.tasks[index]=task;
  showDetail(index);
}

function renderOriginCurrent(){
  const current=$("#task-origin-current"),origin=state.originDevelopment;
  if(!origin){current.hidden=true;current.innerHTML="";return;}
  current.hidden=false;
  current.innerHTML=`<button type="button" class="origin-link" data-open-origin><b>${escapeHtml(origin.code||"Desarrollo")}</b><span>${escapeHtml(origin.name||"Cargando…")}</span></button><button type="button" class="btn btn-light" data-remove-origin>Quitar relación</button>`;
}

window.resetTaskRelationControl=function(){
  relationSearchGeneration++;
  state.originDevelopment=null;
  $("#task-origin-field").hidden=true;
  $("#task-origin-current").hidden=true;
  $("#task-origin-current").innerHTML="";
  $("#task-origin-search").value="";
  $("#task-origin-search").hidden=false;
  $("#task-origin-results").innerHTML="";
  $("#task-related-errors").hidden=true;
  $("#task-related-errors").innerHTML="";
};

window.renderTaskRelationControl=async function(task=null){
  const category=$("#task-category").value,field=$("#task-origin-field"),search=$("#task-origin-search"),results=$("#task-origin-results"),related=$("#task-related-errors");
  const supported=category==="error"||category==="desarrollo";
  field.hidden=!supported;
  results.innerHTML="";
  search.value="";
  if(!supported)return;
  if(category==="error"){
    const projectId=task?.project_id??state.projectForNew?.id??null;
    $("#task-origin-label").textContent="Desarrollo de origen (opcional)";
    $("#task-origin-help").textContent=projectId?"La búsqueda mostrará únicamente desarrollos del proyecto seleccionado.":"Relaciona este error con un desarrollo sin modificar responsable, prioridad, fechas, planificación o proyecto.";
    search.hidden=false;related.hidden=true;related.innerHTML="";
    if(task?.category==="error")state.originDevelopment=task.origin_development_id?{id:task.origin_development_id,code:"Desarrollo",name:"Cargando…"}:null;
    renderOriginCurrent();
    if(task?.category==="error"&&task.origin_development_id){
      const expectedTask=task.id;
      try{
        const data=await api(`/api/tasks/error/${task.id}/relations`);
        if(state.editing?.id!==expectedTask)return;
        state.originDevelopment=data.origin_development;
        renderOriginCurrent();
      }catch(error){results.innerHTML=`<p>${escapeHtml(error.message)}</p>`;}
    }
    return;
  }
  state.originDevelopment=null;
  $("#task-origin-label").textContent="Errores asociados";
  $("#task-origin-help").textContent="Errores que registran este desarrollo como origen. La relación no altera su planificación ni proyecto.";
  $("#task-origin-current").hidden=true;search.hidden=true;related.hidden=false;
  if(!task||task.category!=="desarrollo"){related.innerHTML='<p class="muted-note">Guarda el desarrollo para poder relacionar errores.</p>';return;}
  related.innerHTML='<p class="muted-note">Consultando errores asociados…</p>';
  const expectedTask=task.id;
  try{
    const data=await api(`/api/tasks/desarrollo/${task.id}/relations`);
    if(state.editing?.id!==expectedTask)return;
    related.innerHTML=data.related_errors.length?data.related_errors.map(error=>`<button type="button" data-related-error="${error.id}"><b>${escapeHtml(error.code)}</b><span>${escapeHtml(error.name)}</span><small>${escapeHtml(error.assignee)} · ${escapeHtml(error.status)}</small></button>`).join(""):'<p class="muted-note">Este desarrollo no tiene errores asociados.</p>';
    related._tasks=data.related_errors;
  }catch(error){related.innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;}
};

window.handleTaskRelationCategoryChange=function(){
  const category=$("#task-category").value;
  if(category!=="error")state.originDevelopment=null;
  const task=state.editing?.category===category?state.editing:null;
  renderTaskRelationControl(task);
};

$("#task-origin-search").addEventListener("input",async event=>{
  const query=event.target.value.trim(),results=$("#task-origin-results"),generation=++relationSearchGeneration;
  if(query.length<2){results.innerHTML="";return;}
  try{
    const projectId=state.editing?.project_id??state.projectForNew?.id??null;
    const data=await api(`/api/developments/search?q=${encodeURIComponent(query)}${projectId?`&project_id=${projectId}`:""}`);
    if(generation!==relationSearchGeneration)return;
    const developments=data.developments.filter(item=>item.id!==state.editing?.id);
    results.innerHTML=developments.length?developments.map(item=>`<button type="button" data-origin-development="${item.id}"><b>${escapeHtml(item.code)}</b><span>${escapeHtml(item.name)}</span><small>${escapeHtml(item.assignee)}</small></button>`).join(""):'<p>Sin desarrollos coincidentes.</p>';
    results._tasks=developments;
  }catch(error){if(generation===relationSearchGeneration)results.innerHTML=`<p>${escapeHtml(error.message)}</p>`;}
});

$("#task-origin-field").addEventListener("click",event=>{
  const selected=event.target.closest("[data-origin-development]");
  if(selected){state.originDevelopment=$("#task-origin-results")._tasks?.find(item=>item.id===Number(selected.dataset.originDevelopment))||null;$("#task-origin-results").innerHTML="";$("#task-origin-search").value="";renderOriginCurrent();return;}
  if(event.target.closest("[data-remove-origin]")){state.originDevelopment=null;renderOriginCurrent();return;}
  if(event.target.closest("[data-open-origin]")){relationTaskOpen(state.originDevelopment);return;}
  const related=event.target.closest("[data-related-error]");
  if(related)relationTaskOpen($("#task-related-errors")._tasks?.find(item=>item.id===Number(related.dataset.relatedError)));
});

function qualityTable(headers,rows){
  return `<div class="quality-table-wrap"><table class="quality-table"><thead><tr>${headers.map(item=>`<th>${escapeHtml(item)}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

window.loadQualityStats=async function(){
  if(!state.config)return;
  $("#quality-summary").innerHTML='<p class="muted-note">Calculando indicadores…</p>';
  try{
    const data=await api("/api/quality-stats");qualityState.data=data;
    const summary=[['Desarrollos',data.summary.developments],['Errores registrados',data.summary.errors],['Errores asociados',data.summary.linked_errors],['Origen desconocido',data.summary.unknown_origin],['Desarrollos con errores',data.summary.developments_with_errors],['Errores por desarrollo',`${data.summary.error_rate}%`]];
    $("#quality-summary").innerHTML=summary.map(([label,value])=>`<article><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></article>`).join("");
    $("#quality-development-owners").innerHTML=qualityTable(['Responsable','Proyectos','Desarrollos','Con errores','Errores asociados','Tasa'],data.development_owners.map(item=>`<tr><td>${escapeHtml(item.assignee)}</td><td>${item.projects}</td><td>${item.developments}</td><td>${item.developments_with_errors}</td><td>${item.linked_errors}</td><td>${item.error_rate}%</td></tr>`));
    $("#quality-correction-owners").innerHTML=qualityTable(['Responsable','Errores','Pendientes','Terminados','Sin origen'],data.correction_owners.map(item=>`<tr><td>${escapeHtml(item.assignee)}</td><td>${item.errors}</td><td>${item.pending}</td><td>${item.completed}</td><td>${item.unknown_origin}</td></tr>`));
    $("#quality-developments").innerHTML=qualityTable(['Proyecto','Responsable','Desarrollos','Errores','Pendientes','Terminados','Responsables corrección'],data.projects.map(item=>`<tr class="quality-development-row" data-quality-project="${item.id}"><td><b>${escapeHtml(item.code)}</b><small>${escapeHtml(item.name)}</small></td><td>${escapeHtml(item.assignee)}</td><td>${item.development_count}</td><td>${item.error_count}</td><td>${item.pending_errors}</td><td>${item.completed_errors}</td><td>${escapeHtml(item.correction_assignees.join(', ')||'—')}</td></tr>`));
  }catch(error){$("#quality-summary").innerHTML=`<p class="muted-note">${escapeHtml(error.message)}</p>`;}
};

$("#quality-refresh").addEventListener("click",loadQualityStats);
$("#quality-developments").addEventListener("click",event=>{
  const row=event.target.closest("[data-quality-project]");if(!row)return;
  projectState.selected={id:Number(row.dataset.qualityProject)};location.hash="projects";switchView();
});
