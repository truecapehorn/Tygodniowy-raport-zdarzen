const C='parts-v2', SHELL=['/mobile/parts','/static/pwa/label.js','/static/pwa/app.js'];
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(SHELL))));
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);
 if(e.request.method!=='GET'||!SHELL.includes(u.pathname))return;
 e.respondWith(fetch(e.request).then(r=>{if(r.ok&&!r.redirected){const x=r.clone();caches.open(C).then(c=>c.put(e.request,x))}return r})
 .catch(()=>caches.match(e.request)))});
