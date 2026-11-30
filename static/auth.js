"use strict";
window.authState = {user:null};

async function authRequest(path, options={}) {
  const response = await fetch(path, {cache:"no-store", ...options});
  let data = {};
  try {data = await response.json();} catch {}
  if(response.status === 403 && String(data.error || "").includes("Sesión de página vencida")) {
    window.__forceReload = true;
    window.location.reload();
    throw new Error("Actualizando la sesión de seguridad…");
  }
  if(!response.ok) throw new Error(data.error || "No se pudo completar la operación.");
  return data;
}

function applyUser(user) {
  authState.user = user || null;
  document.querySelector("#current-user").textContent = user ? user.username : "";
  document.querySelector("#logout").hidden = !user;
  document.querySelectorAll(".admin-only").forEach(element=>element.hidden = user?.role !== "admin");
  document.querySelector("#notification-center").hidden = !user;
  if(user && window.loadNotifications) window.loadNotifications();
  if(!user && window.resetNotifications) window.resetNotifications();
}

function showLogin(message="") {
  applyUser(null);
  const dialog = document.querySelector("#login-dialog");
  const error = document.querySelector("#login-error");
  error.textContent = message;
  error.hidden = !message;
  if(!dialog.open) dialog.showModal();
  document.querySelector("#login-username").focus();
}

window.handleUnauthorized = () => {
  if(window.__forceReload) return;
  window.__forceReload = true;
  window.location.reload();
};

window.bootstrapAuth = async function() {
  try {
    const session = await authRequest("/api/session");
    if(!session.authenticated) return showLogin();
    applyUser(session.user);
    await refresh();
    switchView();
  } catch(error) {showLogin(error.message);}
};

document.querySelector("#login-form").addEventListener("submit", async event=>{
  event.preventDefault();
  const error = document.querySelector("#login-error");
  error.hidden = true;
  const button = event.submitter;
  button.disabled = true;
  try {
    const result = await authRequest("/api/login", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({username:document.querySelector("#login-username").value,password:document.querySelector("#login-password").value})});
    applyUser(result.user);
    document.querySelector("#login-password").value = "";
    document.querySelector("#login-dialog").close();
    await refresh();
    switchView();
  } catch(exc) {error.textContent=exc.message;error.hidden=false;}
  finally {button.disabled=false;}
});

document.querySelector("#logout").addEventListener("click", async ()=>{
  try {await authRequest("/api/logout", {method:"POST",headers:{"X-CSRF-Token":state.csrf}});} catch {}
  state.config=null; state.tasks=[]; state.loaded=false; state.csrf="";
  location.hash="board";
  showLogin();
});
document.querySelector("#login-dialog").addEventListener("cancel", event=>event.preventDefault());

function auditDescription(item) {
  const names = {"auth.login":"Inicio de sesión","auth.logout":"Cierre de sesión","auth.login_failed":"Intento de acceso fallido","user.bootstrap_admin":"Administrador permanente creado","user.create":"Usuario creado","user.assignee_update":"Responsable de usuario actualizado","task.create":"Tarea creada","task.update":"Tarea actualizada","task.reschedule":"Tarea reprogramada","task.origin_development_change":"Desarrollo de origen modificado","project.create":"Proyecto creado","project.update":"Proyecto actualizado","task.project_link":"Tarea asociada a proyecto","task.project_unlink":"Tarea desvinculada de proyecto","file.associate":"Archivos asociados","file.request_create":"Solicitud de archivos creada","file.request_response":"Respuesta de disponibilidad","file.request_approved":"Solicitud de archivos aprobada","file.request_rejected":"Solicitud de archivos rechazada","file.request_auto_approved":"Aprobación automática","file.request_auto_approval_exception":"Aprobación por excepción de diez minutos","file.release_on_completion":"Archivos liberados al terminar","file.upload_rule_add":"Ruta nocturna configurada","file.upload_rule_remove":"Ruta nocturna retirada","upload.request_create":"Solicitud de subida creada","upload.transfer_command_generate":"Comando SCP generado","upload.request_confirm":"Subida confirmada","upload.task_status_changed":"Tarea marcada como Subida"};
  const details = item.details || {};
  const subject = details.code || details.username || details.user_id || "";
  return `${names[item.action] || item.action}${subject ? ` · ${subject}` : ""}`;
}

window.loadAdmin = async function() {
  if(authState.user?.role !== "admin" || !state.csrf) return;
  try {
    const [usersResult,auditResult,rulesResult] = await Promise.all([authRequest("/api/users"),authRequest("/api/audit"),authRequest("/api/file-upload-rules")]);
    const assigneeSelect=document.querySelector("#new-user-assignee"),before=assigneeSelect.value;assigneeSelect.replaceChildren(new Option("Sin asociación",""),...state.config.people.map(person=>new Option(person,person)));assigneeSelect.value=state.config.people.includes(before)?before:"";
    document.querySelector("#users-list").innerHTML = usersResult.users.map(user=>`<div class="user-row user-assignee-row"><span class="team-avatar">${escapeHtml(user.username.slice(0,1).toUpperCase())}</span><div><strong>${escapeHtml(user.username)}</strong><small>${escapeHtml(user.role === "admin" ? "Administrador" : "Usuario")}${user.permanent ? " · Permanente" : ""}</small></div><select class="form-select" data-user-assignee="${user.id}"><option value="">Sin asociación</option>${state.config.people.map(person=>`<option value="${escapeHtml(person)}" ${user.assignee===person?'selected':''}>${escapeHtml(person)}</option>`).join('')}</select><button type="button" class="btn btn-light" data-save-user-assignee="${user.id}">Guardar</button></div>`).join("") || '<p class="muted-note">No hay usuarios.</p>';
    document.querySelector("#audit-list").innerHTML = auditResult.audit.map(item=>`<div class="audit-row"><div><strong>${escapeHtml(auditDescription(item))}</strong><small>por ${escapeHtml(item.actor || "system")}</small></div><time>${escapeHtml(new Date(item.created_at).toLocaleString("es-CO"))}</time></div>`).join("") || '<p class="muted-note">Aún no hay actividad.</p>';
    document.querySelector("#night-upload-rules").innerHTML = rulesResult.rules.map(rule=>`<div class="night-upload-rule"><span><b>🌙 ${escapeHtml(rule.name)}</b><small>${escapeHtml(rule.path)} · por ${escapeHtml(rule.created_by)}</small></span><button type="button" class="btn btn-light" data-remove-night-path="${escapeHtml(rule.path)}">Quitar</button></div>`).join("") || '<p class="muted-note">No hay rutas nocturnas. Todas se consideran diurnas.</p>';
  } catch(error) {notice(error.message,"danger");}
};

document.querySelector("#night-upload-rule-form").addEventListener("submit",async event=>{
  event.preventDefault();const message=document.querySelector("#night-upload-rule-message"),button=event.submitter;button.disabled=true;message.textContent="Guardando…";
  try{await authRequest("/api/file-upload-rules",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify({path:document.querySelector("#night-upload-path").value})});event.target.reset();message.textContent="Ruta clasificada como subida nocturna.";await loadAdmin();}
  catch(error){message.textContent=error.message;}finally{button.disabled=false;}
});
document.querySelector("#night-upload-rules").addEventListener("click",async event=>{
  const button=event.target.closest("[data-remove-night-path]");if(!button)return;button.disabled=true;
  try{await authRequest("/api/file-upload-rules",{method:"DELETE",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify({path:button.dataset.removeNightPath})});await loadAdmin();}
  catch(error){document.querySelector("#night-upload-rule-message").textContent=error.message;button.disabled=false;}
});

document.querySelector("#users-list").addEventListener("click",async event=>{
  const button=event.target.closest("[data-save-user-assignee]");if(!button)return;const id=Number(button.dataset.saveUserAssignee),select=document.querySelector(`[data-user-assignee="${id}"]`);button.disabled=true;
  try{await authRequest(`/api/users/${id}`,{method:"PUT",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify({assignee:select.value||null})});notice("Responsable asociado al usuario.","success");await loadAdmin();}
  catch(error){notice(error.message,"danger");button.disabled=false;}
});

document.querySelector("#user-form").addEventListener("submit", async event=>{
  event.preventDefault();
  const message=document.querySelector("#user-form-message"), button=event.submitter;
  button.disabled=true; message.textContent="Creando…";
  try {
    const result=await authRequest("/api/users",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:JSON.stringify({username:document.querySelector("#new-username").value,password:document.querySelector("#new-password").value,role:document.querySelector("#new-role").value,assignee:document.querySelector("#new-user-assignee").value||null})});
    event.target.reset(); message.textContent=`Usuario ${result.user.username} creado.`; await loadAdmin();
  } catch(error) {message.textContent=error.message;}
  finally {button.disabled=false;}
});
