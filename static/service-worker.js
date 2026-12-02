// ALFRED's service worker: shows Web Push notifications (decrypted by the browser) and opens ALFRED when one is tapped.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));

self.addEventListener("push", event => {
    let data = {};
    try { data = event.data ? event.data.json() : {}; } catch (_error) { data = { body: event.data ? event.data.text() : "" }; }
    event.waitUntil(self.registration.showNotification(data.title || "ALFRED", {
        body: data.body || "", icon: "/static/icons/alfred-192.png", badge: "/static/icons/alfred-192.png",
        data: { url: typeof data.url === "string" && data.url.startsWith("/") ? data.url : "/" }
    }));
});

self.addEventListener("notificationclick", event => {
    event.notification.close();
    const url = new URL(event.notification.data?.url || "/", self.location.origin).href;
    event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(windows => {
        const open = windows.find(client => client.url.startsWith(self.location.origin));
        return open ? open.navigate(url).then(client => client && client.focus()) : self.clients.openWindow(url);
    }));
});
