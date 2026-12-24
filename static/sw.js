// Shows an alert that came in, also when the site is closed, and opens the right page when it is tapped. It keeps no copies of pages.
self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('push',e=>{
  let d={};try{d=e.data.json();}catch(x){}
  e.waitUntil(self.registration.showNotification(String(d.t||'Research Terminal'),{body:String(d.b||''),tag:d.g||undefined,renotify:!!d.g,icon:'/icon-512.png',badge:'/icon-180.png',data:{u:String(d.u||'/')}}));
});
self.addEventListener('notificationclick',e=>{
  e.notification.close();
  let u;try{u=new URL(e.notification.data.u,self.location.origin);}catch(x){}
  const go=u&&u.origin===self.location.origin?u.href:self.location.origin+'/';
  e.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(async L=>{
    for(const c of L)if(c.focus){try{await c.focus();if(c.navigate)await c.navigate(go);return;}catch(x){}}
    return self.clients.openWindow(go);}));
});
