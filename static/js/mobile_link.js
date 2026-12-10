// ALFRED Link phones (LINK2-002..004): pairing with a passkey, short tokens, refresh signed by this phone's own key, wipe on
// revoke, and a queue of files waiting to reach the PC. IndexedDB holds a non-extractable signing key, the device id and
// refresh token, and queued files encrypted with a non-extractable AES-GCM key that is replaced every 7 days.
// Loaded by the phone pages and by the phone's service worker (Background Sync), so it uses self, never window.
(() => {
    const DB = "alfred-link", STORE = "keys", QUEUE = "queue", KEY_DAYS = 7;
    const enc = new TextEncoder();
    const b64 = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    const unb64 = text => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4)), c => c.charCodeAt(0));
    let access = null, accessUntil = 0;

    function db() {
        return new Promise((resolve, reject) => {
            const open = indexedDB.open(DB, 2);
            open.onupgradeneeded = () => {
                for (const name of [STORE, QUEUE]) if (!open.result.objectStoreNames.contains(name)) open.result.createObjectStore(name);
            };
            open.onsuccess = () => resolve(open.result);
            open.onerror = () => reject(open.error);
        });
    }
    async function keep(key, value) {
        const base = await db();
        await new Promise((resolve, reject) => {
            const tx = base.transaction(STORE, "readwrite");
            tx.objectStore(STORE).put(value, key);
            tx.oncomplete = resolve; tx.onerror = () => reject(tx.error);
        });
        base.close();
    }
    async function read(key) {
        const base = await db();
        const value = await new Promise((resolve, reject) => {
            const request = base.transaction(STORE).objectStore(STORE).get(key);
            request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error);
        });
        base.close();
        return value;
    }
    async function sign(privateKey, text) {
        return b64(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, privateKey, enc.encode(text)));
    }
    async function post(url, body, token) {
        const headers = { "Content-Type": "application/json" };
        if (token) headers.Authorization = `Bearer ${token}`;
        const response = await fetch(url, { method: "POST", headers, body: JSON.stringify(body), credentials: "omit", cache: "no-store" });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw Object.assign(new Error(data.detail || "ALFRED did not answer."), { data, status: response.status });
        return data;
    }

    async function wipe() {
        // A revoked phone keeps nothing: keys, tokens, any queued files and cached pages.
        access = null;
        await new Promise(resolve => { const r = indexedDB.deleteDatabase(DB); r.onsuccess = r.onerror = r.onblocked = resolve; });
        if (self.caches) for (const name of await caches.keys()) await caches.delete(name);
        try { sessionStorage.clear(); localStorage.clear(); } catch (error) { /* storage may be off */ }
    }

    async function pair(ticket, name, show) {
        const options = await post("/pair/api/", { action: "options", ticket });
        const keys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign", "verify"]);
        const made = await navigator.credentials.create({ publicKey: {
            ...options, challenge: unb64(options.challenge), user: { ...options.user, id: unb64(options.user.id) } } });
        const credential = { clientDataJSON: b64(made.response.clientDataJSON), attestationObject: b64(made.response.attestationObject),
                             deviceSignature: await sign(keys.privateKey, `pair.${options.challenge}`) };
        const deviceKey = b64(await crypto.subtle.exportKey("spki", keys.publicKey));
        const { code } = await post("/pair/api/", { action: "register", ticket, name, credential, device_key: deviceKey });
        show(code);
        for (;;) {
            await new Promise(resolve => setTimeout(resolve, 2000));
            const state = await post("/pair/api/", { action: "status", ticket });
            if (state.state === "rejected") throw new Error("The PC did not approve this phone.");
            if (state.state === "approved") {
                await keep("device", { id: state.device, refresh: state.refresh, keys });
                access = state.access; accessUntil = Date.now() + (state.expires_in - 30) * 1000;
                return;
            }
        }
    }

    async function usePasskey(device) {
        const options = await post("/api/m/token/", { action: "challenge", device: device.id });
        const got = await navigator.credentials.get({ publicKey: {
            ...options, challenge: unb64(options.challenge), allowCredentials: options.allowCredentials.map(c => ({ ...c, id: unb64(c.id) })) } });
        return post("/api/m/token/", { action: "passkey", device: device.id, assertion: {
            id: b64(got.rawId), clientDataJSON: b64(got.response.clientDataJSON),
            authenticatorData: b64(got.response.authenticatorData), signature: b64(got.response.signature) } });
    }

    async function signIn({ passkey = false } = {}) {
        const device = await read("device");
        if (!device) return null;
        let tokens;
        try {
            if (passkey) throw Object.assign(new Error("passkey"), { data: { passkey: true } });
            const stamp = Math.floor(Date.now() / 1000);
            tokens = await post("/api/m/token/", { action: "refresh", device: device.id, refresh: device.refresh, stamp,
                                                    signature: await sign(device.keys.privateKey, `refresh.${device.id}.${stamp}.${device.refresh}`) });
        } catch (error) {
            if (error.data?.revoked) { await wipe(); throw error; }
            if (!error.data?.passkey) throw error;
            tokens = await usePasskey(device);
        }
        await keep("device", { ...device, refresh: tokens.refresh });
        access = tokens.access; accessUntil = Date.now() + (tokens.expires_in - 30) * 1000;
        return device;
    }

    async function store(name, work) {
        const base = await db();
        try {
            return await new Promise((resolve, reject) => {
                const tx = base.transaction(name, "readwrite");
                const request = work(tx.objectStore(name));
                tx.oncomplete = () => resolve(request?.result); tx.onerror = () => reject(tx.error);
            });
        } finally {
            base.close();
        }
    }
    const hex = buffer => Array.from(new Uint8Array(buffer), b => b.toString(16).padStart(2, "0")).join("");

    async function queueKey() {
        // A key older than 7 days is dropped with whatever it still protects: files that never reached the PC.
        let saved = await read("queue-key");
        if (saved && Date.now() - saved.created < KEY_DAYS * 86400000) return saved.key;
        await store(QUEUE, queue => queue.clear());
        saved = { key: await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]), created: Date.now() };
        await keep("queue-key", saved);
        return saved.key;
    }

    async function enqueue(files, kind) {
        const key = await queueKey();
        for (const file of files) {
            const plain = await file.arrayBuffer(), iv = crypto.getRandomValues(new Uint8Array(12));
            const item = { name: file.name || "photo.jpg", size: plain.byteLength, kind, iv, created: Date.now(),
                           sha256: hex(await crypto.subtle.digest("SHA-256", plain)),
                           data: await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, plain) };
            await store(QUEUE, queue => queue.put(item, crypto.randomUUID()));
        }
        try { await (await navigator.serviceWorker?.ready)?.sync?.register("alfred-upload"); } catch (error) { /* sent when the page is open */ }
    }

    async function queued() {
        const base = await db();
        const items = await new Promise((resolve, reject) => {
            const found = [], request = base.transaction(QUEUE).objectStore(QUEUE).openCursor();
            request.onsuccess = () => {
                const cursor = request.result;
                if (!cursor) return resolve(found);
                found.push({ id: cursor.key, ...cursor.value });
                cursor.continue();
            };
            request.onerror = () => reject(request.error);
        });
        base.close();
        return items;
    }

    async function sendOne(item, key) {
        const plain = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: item.iv }, key, item.data));
        let state = await call("/api/m/uploads/", { action: "begin", name: item.name, size: item.size, sha256: item.sha256, kind: item.kind });
        if (!state.receipt) {
            for (let index = state.next; index * state.chunk < plain.length; index++) {
                if (!access || Date.now() > accessUntil) await signIn();
                const response = await fetch(`/api/m/uploads/${state.upload}/${index}/`, { method: "POST", credentials: "omit", cache: "no-store",
                    headers: { Authorization: `Bearer ${access}`, "Content-Type": "application/octet-stream" },
                    body: plain.subarray(index * state.chunk, (index + 1) * state.chunk) });
                const data = await response.json().catch(() => ({}));
                if (data.revoked) await wipe();
                if (!response.ok) throw Object.assign(new Error(data.detail || "ALFRED did not answer."), { data, status: response.status });
            }
            state = await call("/api/m/uploads/", { action: "finish", upload: state.upload });
        }
        return state;
    }

    async function flush() {
        // The page and Background Sync can flush at once; one Web Lock (shared with the service worker) sends each file once.
        return self.navigator?.locks ? navigator.locks.request("alfred-upload-queue", sendQueue) : sendQueue();
    }

    async function sendQueue() {
        // A file leaves the phone only when the PC's SHA-256 receipt matches; a file the PC refuses is dropped and named.
        const done = { sent: [], refused: [], waiting: 0 };
        const key = (await read("queue-key"))?.key;
        for (const item of key ? await queued() : []) {
            try {
                const state = await sendOne(item, key);
                if (state.receipt !== item.sha256) throw new Error("The PC's receipt did not match.");
                await store(QUEUE, queue => queue.delete(item.id));
                done.sent.push({ name: item.name, state: state.state, scan: state.scan });
            } catch (error) {
                if (error.data?.revoked) throw error;
                if ([400, 413, 422].includes(error.status)) {
                    await store(QUEUE, queue => queue.delete(item.id));
                    done.refused.push({ name: item.name, reason: error.message });
                } else {
                    done.waiting += 1;
                }
            }
        }
        return done;
    }

    async function call(url, body) {
        if (!access || Date.now() > accessUntil) await signIn();
        const headers = { Authorization: `Bearer ${access}` }, raw = body instanceof Blob;  // APP2-003: a photo goes as-is
        if (body) headers["Content-Type"] = raw ? body.type || "application/octet-stream" : "application/json";
        const response = await fetch(url, { method: body ? "POST" : "GET", headers, body: body && (raw ? body : JSON.stringify(body)),
                                             credentials: "omit", cache: "no-store" });
        const data = await response.json().catch(() => ({}));
        if (data.revoked) await wipe();
        if (!response.ok) throw Object.assign(new Error(data.detail || "ALFRED did not answer."), { data, status: response.status });
        return data;
    }

    self.AlfredLink = { pair, signIn, call, wipe, enqueue, flush, queued: async () => (await queued()).length,
                        paired: async () => !!(await read("device")) };
})();
