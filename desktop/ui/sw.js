// Service worker тонкого клиента ABOP: Web Push (слой 3 уведомлений, HTTPS-домен 20.12).
// Лежит рядом с index.html (/desktop-ui/sw.js), scope — /desktop-ui/.
// push → уведомление ОС даже при закрытой вкладке; клик — фокус окна ABOP и переход в раздел
// (сообщение abopGo), а если окно не открыто — новая вкладка /desktop-ui/?go=<раздел>.
self.addEventListener("install", () => { self.skipWaiting(); });
self.addEventListener("activate", (event) => { event.waitUntil(self.clients.claim()); });

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
    if (typeof data === "string") data = { body: data };
  } catch (e) {
    try { data = { body: event.data ? event.data.text() : "" }; } catch (e2) { data = {}; }
  }
  const title = String(data.title || "ABOP");
  const go = String(data.go || "");
  const options = {
    body: String(data.body || ""),
    tag: String(data.tag || "abop"),
    renotify: true,
    data: { go: go },
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const go = (event.notification.data && event.notification.data.go) || "";
  event.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of all) {
      if (client.url.indexOf("/desktop-ui/") >= 0) {
        try { await client.focus(); } catch (e) { /* окно не поднять — откроем заново */ }
        try { client.postMessage({ abopGo: go }); } catch (e) { /* нет — откроем заново */ }
        return;
      }
    }
    const url = "/desktop-ui/" + (go ? "?go=" + encodeURIComponent(go) : "");
    await self.clients.openWindow(url);
  })());
});
