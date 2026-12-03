// Settings > Phone notifications (Web Push): subscribe this device, pick the briefing hour, test, or turn off.
(function () {
    const $ = id => document.getElementById(id), URL = "/api/settings/web-push/", esc = v => Alfred.escapeHtml(String(v ?? ""));
    if (!$("settingsWebPush")) return;
    const supported = window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
    let mine = null;

    function say(text, kind) {
        $("webPushFeedback").className = text ? `alert alert-${kind} mb-2` : "d-none alert mb-2";
        $("webPushFeedback").textContent = text;
    }
    const key = text => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - text.length % 4) % 4)), c => c.charCodeAt(0));
    const registration = () => navigator.serviceWorker.register("/service-worker.js", { scope: "/" }).then(() => navigator.serviceWorker.ready);

    function render(data) {
        $("webPushOn").classList.toggle("d-none", !supported || Boolean(mine));
        $("webPushOff").classList.toggle("d-none", !mine);
        $("webPushTest").classList.toggle("d-none", !data.devices.length);
        $("webPushHourForm").classList.toggle("d-none", !data.devices.length);
        $("webPushAlertsForm").classList.toggle("d-none", !data.devices.length);
        $("webPushHour").value = data.hour === null ? "" : String(data.hour);
        $("webPushAlerts").checked = data.alerts;
        $("webPushSunday").checked = data.sunday;
        $("webPushQuietFrom").value = data.quiet ? String(data.quiet[0]) : "";
        $("webPushQuietTo").value = data.quiet ? String(data.quiet[1]) : "";
        if (data.held) $("webPushHeld").textContent = `${data.held} notification(s) held until quiet hours end.`;
        $("webPushStatus").textContent = !supported ? "This browser or address cannot show notifications. Open ALFRED on this PC, or at an HTTPS address your phone trusts."
            : mine ? "On for this device." : "Off for this device.";
        $("webPushDevices").innerHTML = data.devices.map(d => `<li>${esc(d.name)}, added ${esc(d.added)}</li>`).join("");
    }

    function post(body, done) {
        return Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify(body) }).then(data => { render(data); if (done) say(done(data), "success"); return data; })
            .catch(error => say(error.message, "danger"));
    }

    $("webPushOn").addEventListener("click", async event => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
            if (await Notification.requestPermission() !== "granted") throw new Error("Notifications are blocked for ALFRED in this browser's site settings.");
            const status = await Alfred.fetchJSON(URL);
            mine = await (await registration()).pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key(status.public_key) });
            await post({ action: "subscribe", subscription: mine.toJSON(), name: /Android|iPhone|iPad/.test(navigator.userAgent) ? "Phone" : "Computer" }, () => "Notifications are on for this device.");
        } catch (error) {
            say(error.message, "danger");
        } finally {
            button.disabled = false;
        }
    });
    $("webPushOff").addEventListener("click", async () => {
        const endpoint = mine && mine.endpoint;
        if (mine) await mine.unsubscribe().catch(() => {});
        mine = null;
        post({ action: "remove", endpoint }, () => "Notifications are off for this device.");
    });
    $("webPushTest").addEventListener("click", () => post({ action: "test" }, data => data.delivered ? "Sent. It should appear within a minute." : "No device accepted it; turn notifications off and on again."));
    $("webPushHourForm").addEventListener("submit", event => {
        event.preventDefault();
        const value = $("webPushHour").value;
        post({ action: "hour", hour: value === "" ? null : Number(value) }, data => data.hour === null ? "Daily briefing off." : `Daily briefing at ${String(data.hour).padStart(2, "0")}:00.`);
    });
    $("webPushAlertsForm").addEventListener("submit", event => {
        event.preventDefault();
        const from = $("webPushQuietFrom").value, to = $("webPushQuietTo").value;
        if ((from === "") !== (to === "")) { say("Choose both quiet hours, or Off for both.", "danger"); return; }
        post({ action: "alerts", alerts: $("webPushAlerts").checked, sunday: $("webPushSunday").checked, quiet: from === "" ? null : [Number(from), Number(to)] },
            data => `Money alerts ${data.alerts ? "on" : "off"}; Sunday summary ${data.sunday ? "on" : "off"}; quiet hours ${data.quiet ? `${String(data.quiet[0]).padStart(2, "0")}:00 to ${String(data.quiet[1]).padStart(2, "0")}:00` : "off"}.`);
    });

    (supported ? registration().then(r => r.pushManager.getSubscription()).then(found => { mine = found; }).catch(() => {}) : Promise.resolve())
        .then(() => Alfred.fetchJSON(URL)).then(render).catch(error => say(error.message, "danger"));
})();
