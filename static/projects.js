"use strict";
window.projectState = {projects:[], selected:null, tasks:[], candidates:[], editing:null, taskMatches:[]};
let projectTaskSearchGeneration=0;

function projectStatusClass(status) {return status === "Terminado" ? "done" : status === "En curso" ? "active" : "pending";}
function projectDate(value) {return value ? formatDate(value, true) : "Sin registrar";}

window.loadProjectData = async function(renderView=true) {
  if(!state.config) return;
  const data=await api("/api/projects");
  projectState.projects=data.projects;
  if(renderView) renderProjects();
};

window.loadProjects = async function() {
  if(!state.config) return;
  try {
    await loadProjectData(false);
    populateProjectControls();
    renderProjects();
    if(projectState.selected) await openProject(projectState.selected.id);
  } catch(error) {notice(error.message,"danger");}
};

function populateProjectControls() {
  if(!state.config?.people) return;
  const preserve=(selector,values,empty)=>{const el=$(selector),current=el.value;el.replaceChildren(new Option(empty,""),...values.map(value=>new Option(value,value)));if([...el.options].some(option=>option.value===current))el.value=current;};
  preserve("#project-filter-person",state.config.people,"Todos");
  preserve("#project-assignee",state.config.people,"Selecciona una persona");
}

function projectFiltered() {
  const person=$("#project-filter-person").value,status=$("#project-filter-status").value;
  return projectState.projects.filter(project=>(!person||project.assignee===person)&&(!status||project.status===status));
}

function renderProjectStats() {
  if(!state.config?.people){$("#project-person-stats").innerHTML="";return;}
  const grouped=state.config.people.map(person=>{
    const projects=projectState.projects.filter(project=>project.assignee===person);
    return {person, total:projects.length, pending:projects.filter(p=>p.status==="Pendiente").length,
      active:projects.filter(p=>p.status==="En curso").length, done:projects.filter(p=>p.status==="Terminado").length,
      tasks:projects.reduce((sum,p)=>sum+p.task_count,0), days:projects.reduce((sum,p)=>sum+p.estimated_days,0)};
  });
  $("#project-person-stats").innerHTML=grouped.map(item=>`<article><strong>${escapeHtml(item.person)}</strong><span>${item.total} proyectos</span><small>${item.pending} pendientes · ${item.active} en curso · ${item.done} terminados</small><small>${item.tasks} tareas · ${item.days} días estimados</small></article>`).join("");
}

function renderProjects() {
  if(!state.config)return;
  renderProjectStats();
  const projects=projectFiltered();
  $("#projects-list").innerHTML=projects.length?projects.map(project=>`<button type="button" class="project-card ${projectState.selected?.id===project.id?'selected':''}" data-project-id="${project.id}"><span><b>${escapeHtml(project.code)}</b><i class="project-status ${projectStatusClass(project.status)}">${escapeHtml(project.status)}</i></span><strong>${escapeHtml(project.name)}</strong><small>${escapeHtml(project.assignee)} · ${project.completed_task_count}/${project.task_count} tareas</small><span class="project-progress"><i style="width:${project.progress}%"></i></span><small>${project.progress}% completado</small></button>`).join(""):empty("No hay proyectos para mostrar","Cambia los filtros o crea un proyecto.");
}

window.openProject = async function(id) {
  try {
    const linked=await api(`/api/projects/${id}/tasks`);
    projectState.selected=linked.project;projectState.tasks=linked.tasks;projectState.candidates=[];
    renderProjects();renderProjectDetail();
  } catch(error){notice(error.message,"danger");}
};

function renderProjectDetail() {
  const project=projectState.selected, container=$("#project-detail");
  if(!project){container.hidden=true;return;}
  container.hidden=false;
  const tasks=projectState.tasks.sort((a,b)=>Number(b.priority)-Number(a.priority));
  container.innerHTML=`<div class="project-detail-head"><div><span class="eyebrow">${escapeHtml(project.code)} · ${escapeHtml(project.status)}</span><h2>${escapeHtml(project.name)}</h2><p>${escapeHtml(project.description||"Sin descripción")}</p><small>Creado por ${escapeHtml(project.created_by)} · ${escapeHtml(new Date(project.created_at).toLocaleString("es-CO"))} · Último cambio ${escapeHtml(new Date(project.last_modified).toLocaleString("es-CO"))}</small></div><button class="btn btn-light" data-project-action="edit">Editar</button></div>
  <div class="project-metrics"><div><span>Avance</span><strong>${project.progress}%</strong></div><div><span>Tareas</span><strong>${project.completed_task_count}/${project.task_count}</strong></div><div><span>Responsable</span><strong>${escapeHtml(project.assignee)}</strong></div></div>
  <div class="project-progress large"><i style="width:${project.progress}%"></i></div>
  <dl class="project-dates"><div><dt>Inicio planeado</dt><dd>${projectDate(project.planned_start)}</dd></div><div><dt>Final planeado</dt><dd>${projectDate(project.planned_end)}</dd></div><div><dt>Inicio real</dt><dd>${projectDate(project.actual_start)}</dd></div><div><dt>Final real</dt><dd>${projectDate(project.actual_end)}</dd></div></dl>
  <div class="project-task-actions"><button class="btn btn-primary" data-project-action="new-task">＋ Crear tarea en el proyecto</button><div class="project-task-search"><input id="project-task-search" class="form-control" type="search" placeholder="Buscar tarea por código o nombre" autocomplete="off"><div id="project-task-results" class="search-results"></div></div></div>
  <div class="project-task-list"><h3>Tareas del proyecto</h3>${tasks.length?tasks.map(task=>`<div><button type="button" data-project-task="${task.id}"><b>${escapeHtml(task.code)}</b><span>${escapeHtml(task.name)}</span><small>Prioridad ${escapeHtml(task.priority)} · ${escapeHtml(task.status)}</small></button><button type="button" class="btn btn-light" data-unlink-task="${task.id}">Desvincular</button></div>`).join(""):'<p class="muted-note">Este proyecto todavía no tiene tareas.</p>'}</div>`;
}

function openProjectForm(project=null) {
  if(!state.config?.people){notice("La configuración todavía se está cargando.","warning");return;}
  projectState.editing=project;
  $("#project-form").reset();populateProjectControls();
  $("#project-form-title").textContent=project?"Editar proyecto":"Nuevo proyecto";
  if(project){$("#project-name").value=project.name;$("#project-description").value=project.description||"";$("#project-assignee").value=project.assignee;}
  $("#project-form-error").hidden=true;$("#project-dialog").showModal();
}

$("#project-form").addEventListener("submit",async event=>{
  event.preventDefault();if(!event.target.reportValidity())return;
  const editing=projectState.editing,payload={name:$("#project-name").value,description:$("#project-description").value,assignee:$("#project-assignee").value};
  if(editing)payload.revision=editing.revision;
  try{const result=await api(editing?`/api/projects/${editing.id}`:"/api/projects",{method:editing?"PUT":"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify(payload)});$("#project-dialog").close();projectState.selected=result.project;await loadProjects();notice(`Proyecto ${result.project.code} guardado.`,"success");}
  catch(error){$("#project-form-error").textContent=error.message;$("#project-form-error").hidden=false;}
});

$("#new-project").addEventListener("click",()=>openProjectForm());
$("#close-project-form").addEventListener("click",()=>$("#project-dialog").close());
$("#cancel-project-form").addEventListener("click",()=>$("#project-dialog").close());
["#project-filter-person","#project-filter-status"].forEach(selector=>$(selector).addEventListener("change",renderProjects));
$("#projects-list").addEventListener("click",event=>{const button=event.target.closest("[data-project-id]");if(button)openProject(Number(button.dataset.projectId));});
$("#project-detail").addEventListener("click",async event=>{
  const action=event.target.closest("[data-project-action]")?.dataset.projectAction;
  try{
    if(action==="edit")openProjectForm(projectState.selected);
    if(action==="new-task")startProjectTask(projectState.selected);
    const linkTask=event.target.closest("[data-link-task]");
    if(linkTask){await api(`/api/projects/${projectState.selected.id}/tasks`,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify({task_id:Number(linkTask.dataset.linkTask)})});await refresh(true);await openProject(projectState.selected.id);}
    const unlink=event.target.closest("[data-unlink-task]");
    if(unlink){await api(`/api/projects/${projectState.selected.id}/tasks/${unlink.dataset.unlinkTask}`,{method:"DELETE",headers:{"X-CSRF-Token":state.csrf}});await refresh(true);await openProject(projectState.selected.id);}
    const taskButton=event.target.closest("[data-project-task]");
    if(taskButton){const task=projectState.tasks.find(item=>item.id===Number(taskButton.dataset.projectTask));let index=state.tasks.findIndex(item=>item.id===task.id);if(index<0){state.tasks.push(task);index=state.tasks.length-1;}showDetail(index);}
  }catch(error){notice(error.message,"danger");}
});

$("#project-detail").addEventListener("input",async event=>{
  if(event.target.id!=="project-task-search")return;
  const query=event.target.value.trim(),results=$("#project-task-results");
  const generation=++projectTaskSearchGeneration;
  if(query.length<2){results.innerHTML="";return;}
  try{const data=await api(`/api/projects/${projectState.selected.id}/candidates?q=${encodeURIComponent(query)}`);if(generation!==projectTaskSearchGeneration)return;const needle=query.toLocaleLowerCase("es-CO");const matches=data.tasks.filter(task=>[task.code,task.name,task.module,task.description,task.requirements].some(value=>String(value??"").toLocaleLowerCase("es-CO").includes(needle)));projectState.candidates=matches;results.innerHTML=matches.length?matches.map(task=>`<button type="button" data-link-task="${task.id}"><b>${escapeHtml(task.code)}</b><span>${escapeHtml(task.name)}</span><small>${escapeHtml(task.status)} · prioridad ${escapeHtml(task.priority)}</small></button>`).join(""):'<p>Sin tareas compatibles.</p>';}
  catch(error){results.innerHTML=`<p>${escapeHtml(error.message)}</p>`;}
});

window.renderTaskProjectControl=async function(task=null){
  const current=$("#task-project-current"),search=$("#task-project-search"),results=$("#task-project-results");
  results.innerHTML="";search.value="";
  let project=state.projectForNew;
  if(!project && task?.project_id){
    project=projectState.projects.find(item=>item.id===task.project_id);
    if(!project){try{project=(await api(`/api/projects/${task.project_id}`)).project;}catch{} }
  }
  if(project){
    current.hidden=false;search.hidden=true;$("#task-assignee").value=project.assignee;$("#task-assignee").disabled=true;
    const action=task?.project_id?`data-unlink-current="${task.id}"`:'data-clear-task-project="true"';
    current.innerHTML=`<span><b>${escapeHtml(project.code)}</b> · ${escapeHtml(project.name)}</span><button type="button" class="btn btn-light" ${action}>${task?.project_id?'Desvincular':'Quitar'}</button>`;
  }else{
    current.hidden=true;current.innerHTML="";search.hidden=false;$("#task-assignee").disabled=false;
  }
};

$("#task-project-search").addEventListener("input",async event=>{
  const query=event.target.value.trim(),results=$("#task-project-results");
  if(query.length<2){results.innerHTML="";return;}
  const assignee=$("#task-assignee").value;
  try{const data=await api(`/api/projects/search?q=${encodeURIComponent(query)}${assignee?`&assignee=${encodeURIComponent(assignee)}`:''}`);projectState.taskMatches=data.projects;results.innerHTML=data.projects.length?data.projects.map(project=>`<button type="button" data-select-task-project="${project.id}"><b>${escapeHtml(project.code)}</b><span>${escapeHtml(project.name)}</span><small>${escapeHtml(project.assignee)}</small></button>`).join(""):'<p>Sin proyectos compatibles.</p>';}
  catch(error){results.innerHTML=`<p>${escapeHtml(error.message)}</p>`;}
});

$("#task-project-current").addEventListener("click",async event=>{
  try{
    if(event.target.closest("[data-clear-task-project]")){state.projectForNew=null;await renderTaskProjectControl();return;}
    const unlink=event.target.closest("[data-unlink-current]");
    if(unlink&&state.editing){const result=await api(`/api/projects/${state.editing.project_id}/tasks/${state.editing.id}`,{method:"DELETE",headers:{"X-CSRF-Token":state.csrf}});const index=state.tasks.findIndex(task=>task.id===result.task.id);if(index>=0)state.tasks[index]=result.task;state.editing=result.task;await loadProjectData(false);await renderTaskProjectControl(result.task);state.baseline=formValues();notice(`Tarea ${result.task.code} desvinculada.`,"success");}
  }catch(error){notice(error.message,"danger");}
});

$("#task-project-results").addEventListener("click",async event=>{
  const button=event.target.closest("[data-select-task-project]");if(!button)return;
  const project=projectState.taskMatches.find(item=>item.id===Number(button.dataset.selectTaskProject));if(!project)return;
  try{
    if(state.editing){const result=await api(`/api/projects/${project.id}/tasks`,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify({task_id:state.editing.id})});const index=state.tasks.findIndex(task=>task.id===result.task.id);if(index>=0)state.tasks[index]=result.task;state.editing=result.task;await loadProjectData(false);await renderTaskProjectControl(result.task);state.baseline=formValues();notice(`Tarea ${result.task.code} asociada a ${project.code}.`,"success");}
    else{state.projectForNew=project;$("#task-assignee").value=project.assignee;await renderTaskProjectControl();}
  }catch(error){notice(error.message,"danger");}
});

window.startProjectTask=function(project){resetTaskForm();state.projectForNew=project;$("#task-project-context").hidden=false;$("#task-project-context").textContent=`Nueva tarea para ${project.code} · ${project.name}`;$("#task-assignee").value=project.assignee;renderTaskProjectControl();$("#task-cancel").href="#projects";location.hash="create";switchView();};
