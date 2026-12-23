// ASSIST2-025: shows Stop and Snooze on every open page while an alarm or timer rings on this PC (the PC makes the sound).
// The page asks once when it opens, again at the next due time, and whenever the owner's data version changes.
(() => {
    const box = document.getElementById("alarmRing");
    if (!box) return;
    const title = document.getElementById("alarmRingTitle"), when = document.getElementById("alarmRingWhen"), status = document.getElementById("alarmRingStatus");
    const buttons = box.querySelectorAll("[data-alarm]"), LONGEST = 3600000;
    let timer = null, ringing = false;

    function show(data) {
        ringing = data.ringing.length > 0;
        clearTimeout(timer);
        if (ringing) {
            title.textContent = data.ringing.map(item => item.name).join(", ");
            when.textContent = new Date().toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
            if (!box.open) { status.textContent = ""; box.showModal(); }
            timer = setTimeout(load, 5000);  // it may be stopped by voice, on another page, or after ten minutes
            return;
        }
        if (box.open) { box.close(); document.dispatchEvent(new CustomEvent("alfred:action-done")); }
        if (data.next) timer = setTimeout(load, Math.min(Math.max(new Date(data.next) - Date.now(), 0) + 700, LONGEST));
    }
    // Plain fetch: a quiet check must not flash the page progress bar.
    async function call(body) {
        const response = await fetch("/api/ai/alarms/", body
            ? {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json", "X-CSRFToken": getCookie("csrftoken")}, body: JSON.stringify(body)}
            : {credentials: "same-origin", cache: "no-store"});
        if (!response.ok) throw new Error("ALFRED could not reach the alarm. Try again.");
        show(await response.json());
    }
    const load = () => call().catch(() => { timer = setTimeout(load, 30000); });
    async function act(action) {
        buttons.forEach(button => { button.disabled = true; });
        try { await call({action}); } catch (error) { status.textContent = error.message; }
        finally { buttons.forEach(button => { button.disabled = false; }); }
    }
    buttons.forEach(button => button.addEventListener("click", () => act(button.dataset.alarm)));
    box.addEventListener("keydown", event => { if (event.key === "Escape") event.preventDefault(); });  // Escape must not hide a sound that is still playing (closedby="none" in newer browsers)
    document.addEventListener("alfred:action-done", () => { if (!box.open) load(); });
    enableLiveRefresh("alarm-ring", load, {rootId: "alarmRing"});
    window.AlfredAlarm = {act, get ringing() { return ringing; }};
    load();
})();
