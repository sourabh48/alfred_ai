// Settings > Mail and assistant: how long chats are kept, what ALFRED learned, and facts to teach it.
document.addEventListener("DOMContentLoaded", () => {  // chats: the same API and rules as Ask ALFRED
    const $ = id => document.getElementById(id), card = $("settingsChats");
    if (!card) return;
    const form = $("conversationHistoryForm"), consent = $("conversationHistoryConsent"), days = $("conversationHistoryDays");
    const disable = $("conversationHistoryDisable"), clear = $("conversationHistoryClear"), said = $("settingsChatsFeedback");
    let policy = null, busy = true;
    function sync() {
        const locked = busy || !policy?.available;
        consent.disabled = days.disabled = form.querySelector("button").disabled = locked;
        clear.disabled = busy || !policy?.conversations;
        disable.disabled = busy || !(policy?.enabled || policy?.conversations);
        $("settingsChatsStatus").textContent = !policy ? "not known" : !policy.available ? "switched off on this PC"
            : policy.enabled ? `kept on this PC, ${policy.conversations} saved` : "not kept";
    }
    async function load() {
        busy = true; policy = null;
        try { policy = (await Alfred.fetchJSON("/api/ai/conversations/")).policy; days.value = policy.retention_days || ""; }
        catch (error) { said.textContent = error.message || "Your chat setting could not be read."; }
        busy = false; sync();
    }
    async function change(url, options, message) {
        if (busy) return;
        busy = true; sync();
        try { await Alfred.fetchJSON(url, options); consent.checked = false; said.textContent = message; }
        catch (error) { said.textContent = error.message || "Nothing was changed."; }
        await load();
    }
    form.addEventListener("submit", event => {
        event.preventDefault();
        change("/api/ai/conversations/policy/", {method: "PUT", body: JSON.stringify({enabled: true, consent: consent.checked, days: days.value ? Number(days.value) : null})},
            "Chat setting saved.");
    });
    disable.addEventListener("click", () => {
        if (confirm("Stop keeping chats and delete every saved chat? Older backups may still hold them."))
            change("/api/ai/conversations/policy/", {method: "PUT", body: JSON.stringify({enabled: false})}, "Chats are no longer kept, and the saved ones are deleted.");
    });
    clear.addEventListener("click", () => {
        if (confirm("Delete every saved chat? New chats are still kept; older backups may still hold the deleted ones."))
            change("/api/ai/conversations/clear/", {method: "POST", body: JSON.stringify({confirm: true})}, "All saved chats deleted.");
    });
    load();
});
document.addEventListener("DOMContentLoaded", () => {  // a fact the person checked, saved for ALFRED to use
    const form = document.getElementById("intelligenceMemoryForm");
    if (!form) return;
    const text = document.getElementById("intelligenceMemoryText"), level = document.getElementById("intelligenceMemorySensitivity");
    const verified = document.getElementById("intelligenceMemoryVerified"), said = document.getElementById("intelligenceMemoryFeedback");
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (!verified.checked) return;
        const button = form.querySelector("button"); button.disabled = true;
        try {
            await Alfred.fetchJSON("/api/ai/memories/", {method: "POST", body: JSON.stringify({content: {statement: text.value}, provenance: {source: "owner verification in Insights"}, sensitivity: level.value, verified: true})});
            text.value = ""; verified.checked = false; said.textContent = "Fact saved on this PC.";
        } catch (error) { said.textContent = error.message; }
        finally { button.disabled = false; }
    });
    window.addEventListener("pagehide", () => { text.value = ""; verified.checked = false; level.value = "sensitive"; });
});
document.addEventListener("DOMContentLoaded", () => {  // APP2-015: the person's own corrections, each with Undo
    const panel = document.getElementById("correctionsPanel");
    if (!panel) return;
    const list = document.getElementById("correctionsList"), said = document.getElementById("correctionsFeedback");
    const pause = document.getElementById("pauseLearning");  // APP2-006: same switch as the phone's
    pause.addEventListener("change", async () => {
        try {
            const reply = await Alfred.fetchJSON("/api/ai/corrections/", { method: "PUT", body: JSON.stringify({ learning_paused: pause.checked }) });
            pause.checked = reply.learning_paused;
            said.textContent = reply.learning_paused ? "Learning is paused on this PC and your phone." : "Learning is on again.";
        } catch (error) { pause.checked = !pause.checked; said.textContent = error.message || "Not changed. Try again."; }
    });
    async function load() {
        try {
            const data = await Alfred.fetchJSON("/api/ai/corrections/");
            pause.checked = data.learning_paused === true;
            list.replaceChildren(...(data.items.length ? data.items.map(item => {
                const row = Object.assign(document.createElement("li"), { className: "mb-2" });
                const text = Object.assign(document.createElement("span"), {
                    textContent: `${item.verdict === "up" ? "Helpful" : "Wrong"}: ${item.question}${item.correction ? ` → ${item.correction}` : ""} ` });
                const undo = Object.assign(document.createElement("button"), { type: "button", className: "btn btn-outline-secondary btn-sm", textContent: "Undo" });
                undo.setAttribute("aria-label", `Undo: ${item.question}`);
                undo.addEventListener("click", async () => {
                    try {
                        await Alfred.fetchJSON(`/api/ai/corrections/${encodeURIComponent(item.id)}/`, { method: "DELETE" });
                        said.textContent = "Removed. ALFRED no longer uses it."; await load();
                    } catch (error) { said.textContent = error.message || "Not removed. Try again."; }
                });
                row.append(text, undo);
                return row;
            }) : [Object.assign(document.createElement("li"), { textContent: "Nothing yet." })]));
        } catch (error) { said.textContent = error.message || "Your corrections could not be loaded."; }
    }
    Alfred.whenNear(panel, load);
});

