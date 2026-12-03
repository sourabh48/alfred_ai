// The phone app's service worker (scope /m/, LINK2-004): files shared to ALFRED join the encrypted queue, and Background
// Sync sends the queue when the phone is back online. It caches no pages and no data. APP2-008: shared text or a link
// opens in the chat, filled in but not sent, through the page's fragment so it never travels in a request URL.
importScripts("/m/assets/link.js");

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", event => {
    const url = new URL(event.request.url);
    if (event.request.method !== "POST" || url.pathname !== "/m/share/") return;
    event.respondWith((async () => {
        const form = await event.request.formData();
        const files = form.getAll("files").filter(file => file instanceof File && file.size);
        const text = ["title", "text", "url"].map(name => String(form.get(name) || "").trim()).filter(Boolean)
            .filter((value, index, all) => all.indexOf(value) === index).join("\n").slice(0, 1000);
        if (files.length) await AlfredLink.enqueue(files, "keep");
        return Response.redirect(`/m/${files.length || !text ? `?shared=${files.length}` : ""}${text ? `#ask=${encodeURIComponent(text)}` : ""}`, 303);
    })());
});

self.addEventListener("push", event => {
    let data = {};
    try { data = event.data ? event.data.json() : {}; } catch (_error) { data = { body: event.data ? event.data.text() : "" }; }
    event.waitUntil(self.registration.showNotification(data.title || "ALFRED", {
        body: data.body || "", icon: "/m/assets/icon-192.png", badge: "/m/assets/icon-192.png", data: { url: data.url } }));
});

self.addEventListener("notificationclick", event => {
    // Through ALFRED Link only the phone pages answer, so a tap always opens the phone app (APP2-012: with an alert's
    // question filled in when the push carries one).
    event.notification.close();
    const home = new URL("/m/", self.location.origin).href, wanted = event.notification.data?.url || "";
    const url = /^\/m\/(\?go=(ask|snap|today))?(#ask=.*)?$/.test(wanted) ? new URL(wanted, self.location.origin).href : home;
    event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(windows => {
        const open = windows.find(client => client.url.startsWith(home));
        return open ? (url === home ? open.focus() : open.navigate(url).then(client => client && client.focus())) : self.clients.openWindow(url);
    }));
});

async function send() {
    const done = await AlfredLink.flush();
    if (done.waiting) throw new Error("Some files are still waiting; the browser tries again later.");
}
self.addEventListener("sync", event => { if (event.tag === "alfred-upload") event.waitUntil(send()); });
self.addEventListener("periodicsync", event => { if (event.tag === "alfred-upload") event.waitUntil(send()); });
