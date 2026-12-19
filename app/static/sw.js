// LaneSure AI service worker: shows push notifications (also when the app is closed, if Web Push is configured).
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('push', e => {
  let d = {title: 'LaneSure AI', body: 'You have a new alert.'};
  try { d = e.data.json(); } catch (_) {}
  e.waitUntil(self.registration.showNotification(d.title, {body: d.body, tag: d.tag, icon: '/icon.svg', badge: '/icon.svg', data: {url: '/?alerts=1'}}));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({type: 'window'}).then(cs => {
    for (const c of cs) { if ('focus' in c) { c.navigate('/?alerts=1'); return c.focus(); } }
    return self.clients.openWindow('/?alerts=1');
  }));
});
