// Settings > When to leave (L3-LEAVE): the typed start, how the person travels, and which events to leave out.
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), API = "/api/ai/leave/", e = value => Alfred.escapeHtml(String(value ?? ""));
    if (!$("leaveNow")) return;
    const say = text => { $("leaveStatus").textContent = text; };
    let data = null;

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("leaveMode", Object.entries(data.modes).map(([mode, label]) => `<option value="${mode}">${e(label[0].toUpperCase() + label.slice(1))}</option>`).join(""));
        $("leaveOn").checked = data.on; $("leaveStart").value = data.start; $("leaveMode").value = data.mode;
        $("leaveEventsTitle").hidden = !data.on || Boolean(data.problem && !data.events.length);
        Alfred.setHTMLIfChanged("leaveEvents", data.events.map(row => `<li><span><strong>${e(row.title)}</strong><br><small>${e(row.detail)}</small></span>
            <button type="button" class="btn btn-sm btn-outline-secondary ms-auto" data-event="${e(row.id)}" data-off="${!row.off}" aria-label="${row.off ? "Tell me about" : "Leave out"} ${e(row.title)}">${row.off ? "Tell me" : "Leave out"}</button></li>`).join("")
            || (data.on && !data.problem ? "<li>No event with a place in the next 12 hours.</li>" : ""));
        say(data.problem);
    }
    const load = async () => render(await Alfred.fetchJSON(API));
    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})}));
            if (!data.problem) say(done);
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
        }
    }
    $("leaveForm").addEventListener("submit", event => {
        event.preventDefault();
        send("save", {on: $("leaveOn").checked, start: $("leaveStart").value, mode: $("leaveMode").value}, "Saved.");
    });
    $("leaveEvents").addEventListener("click", async event => {
        const button = event.target.closest("[data-event]");
        if (!button) return;
        const id = button.dataset.event, off = button.dataset.off === "true";
        await send("event", {id, off}, off ? "Left out. ALFRED says nothing about it." : "ALFRED tells you when to leave.");
        document.querySelector(`[data-event="${CSS.escape(id)}"]`)?.focus();
    });
    Alfred.whenNear($("leaveNow"), () => load().catch(error => say(error.message || "This could not be loaded.")));
});
