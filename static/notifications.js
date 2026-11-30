"use strict";

window.notificationState={items:[],unread:0,initialized:false,known:new Set(),loading:false};

function notificationStatus(item){
  const labels={pending:"Pendiente",approved:"Aprobada",rejected:"Rechazada",uploaded:"Subida confirmada",cancelled:"Cancelada"};
  return item.action_detail||labels[item.action_status]||"";
}

function renderNotifications(){
  const count=document.querySelector("#notification-count"),list=document.querySelector("#notification-list");
  count.hidden=!notificationState.unread;count.textContent=notificationState.unread>99?"99+":notificationState.unread;
  list.innerHTML=notificationState.items.length?notificationState.items.map(item=>`<button type="button" class="notification-item ${item.read_at?'':'unread'}" data-notification-id="${item.id}" data-target-type="${escapeHtml(item.target_type||'')}" data-target-id="${Number(item.target_id)||0}"><strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.message)}</span><small><time>${escapeHtml(new Date(item.created_at).toLocaleString('es-CO'))}</time><em class="notification-action-status">${escapeHtml(notificationStatus(item))}</em></small></button>`).join(""):'<p class="notification-empty">No tienes notificaciones recientes.</p>';
  const enable=document.querySelector("#enable-browser-notifications");enable.hidden=!("Notification" in window)||Notification.permission!=="default";
}

function showBrowserNotifications(items){
  const newItems=items.filter(item=>!item.read_at&&!notificationState.known.has(item.id));
  items.forEach(item=>notificationState.known.add(item.id));
  if(!notificationState.initialized||!("Notification" in window)||Notification.permission!=="granted")return;
  newItems.forEach(item=>{const alert=new Notification(item.title,{body:item.message,tag:`antijira-${item.id}`});alert.onclick=()=>{window.focus();openNotificationTarget(item.target_type,item.target_id,item.id);alert.close();};});
}

window.loadNotifications=async function(){
  if(!authState.user||!state.csrf||notificationState.loading)return;notificationState.loading=true;
  try{const data=await authRequest("/api/notifications");showBrowserNotifications(data.notifications);notificationState.items=data.notifications;notificationState.unread=data.unread;renderNotifications();notificationState.initialized=true;}
  catch(error){if(!window.__forceReload)console.warn(error.message);}finally{notificationState.loading=false;}
};

window.resetNotifications=function(){notificationState.items=[];notificationState.unread=0;notificationState.initialized=false;notificationState.known.clear();document.querySelector("#notification-panel").hidden=true;renderNotifications();};

async function markNotificationRead(id){
  await authRequest(`/api/notifications/${id}/read`,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:"{}"});
}

async function openNotificationTarget(type,id,notificationId){
  try{await markNotificationRead(notificationId);}catch(error){console.warn(error.message);}
  sessionStorage.setItem("antijiraNotificationTarget",JSON.stringify({type,id}));document.querySelector("#notification-panel").hidden=true;document.querySelector("#notification-bell").setAttribute("aria-expanded","false");
  if(location.hash!=="#files")location.hash="files";else if(window.loadFileModule)await window.loadFileModule();
  await window.loadNotifications();
}

document.querySelector("#notification-bell").addEventListener("click",async event=>{event.stopPropagation();const panel=document.querySelector("#notification-panel"),opening=panel.hidden;panel.hidden=!opening;event.currentTarget.setAttribute("aria-expanded",String(opening));if(opening)await window.loadNotifications();});
document.querySelector("#notification-panel").addEventListener("click",event=>event.stopPropagation());
document.addEventListener("click",()=>{document.querySelector("#notification-panel").hidden=true;document.querySelector("#notification-bell").setAttribute("aria-expanded","false");});
document.querySelector("#notification-list").addEventListener("click",event=>{const item=event.target.closest("[data-notification-id]");if(item)openNotificationTarget(item.dataset.targetType,Number(item.dataset.targetId),Number(item.dataset.notificationId));});
document.querySelector("#notifications-read-all").addEventListener("click",async()=>{try{await authRequest("/api/notifications/read-all",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrf},body:"{}"});await window.loadNotifications();}catch(error){notice(error.message,"danger");}});
document.querySelector("#enable-browser-notifications").addEventListener("click",async()=>{if(!("Notification" in window))return;const permission=await Notification.requestPermission();renderNotifications();if(permission==="granted")notice("Avisos del navegador activados.","success");});
setInterval(()=>{if(authState.user&&!document.hidden)window.loadNotifications();},30000);
