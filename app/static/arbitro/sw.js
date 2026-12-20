const C='liga-ref-v6';
const SHELL=['./','manifest.json','icon-192.png'];
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(SHELL)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>clients.claim())));
/* Al abrir la app se muestra al instante la copia guardada (con su pantalla de arranque), aunque el servidor esté dormido.
   En segundo plano se descarga la versión nueva y se guarda solo si es la app real (no la página de espera de Render). */
function fresh(req){return fetch(req,{cache:'no-store'}).then(r=>{if(r.ok&&(r.headers.get('content-type')||'').includes('text/html')){
  const c=r.clone();c.text().then(t=>{if(t.includes('BOOT:START'))caches.open(C).then(x=>x.put('./',new Response(t,{headers:{'Content-Type':'text/html; charset=utf-8'}})))})}return r})}
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);if(e.request.method!=='GET'||u.pathname.startsWith('/api')||u.pathname==='/healthz')return;
 if(e.request.mode==='navigate'){e.respondWith(caches.match('./').then(hit=>{const net=fresh(e.request).catch(()=>hit);if(hit){e.waitUntil(net.catch(()=>{}));return hit}return net}));return}
 e.respondWith(fetch(e.request).then(r=>{if(r.ok){const c=r.clone();caches.open(C).then(x=>x.put(e.request,c))}return r}).catch(()=>caches.match(e.request)))});
/* Avisos push del administrador */
self.addEventListener('push',e=>{let d={};try{d=e.data?e.data.json():{}}catch(x){d={body:e.data&&e.data.text()}}
 e.waitUntil(self.registration.showNotification(d.title||'Aviso de la liga',{body:d.body||'',icon:'icon-192.png',badge:'icon-192.png',data:{url:d.url||'/arbitro/'},tag:'aviso-'+Date.now()}))});
self.addEventListener('notificationclick',e=>{e.notification.close();const url=(e.notification.data&&e.notification.data.url)||'/arbitro/';
 e.waitUntil(clients.matchAll({type:'window',includeUncontrolled:true}).then(ws=>{for(const w of ws){if(w.url.includes('/arbitro/')&&'focus' in w)return w.focus()}return clients.openWindow(url)}))});
