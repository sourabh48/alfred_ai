// Settings > WhatsApp (ASSIST2-018): on/off, a one-time code links one number, the optional briefing, unlink.
(function () {
    const $ = id => document.getElementById(id), URL = "/api/settings/whatsapp/";
    if (!$("settingsWhatsapp")) return;

    function say(text, kind) {
        const box = $("whatsappFeedback");
        box.className = text ? `alert alert-${kind} mb-2` : "d-none alert mb-2";
        box.textContent = text;
    }

    function render(data) {
        $("whatsappSwitch").classList.toggle("d-none", !data.keys_saved);
        $("whatsappSwitch").textContent = data.on ? "Turn WhatsApp off" : "Turn WhatsApp on";
        $("whatsappSwitch").dataset.on = data.on ? "1" : "";
        $("whatsappCode").classList.toggle("d-none", !data.on);
        $("whatsappUnlink").classList.toggle("d-none", !data.linked);
        $("whatsappSetup").open = !data.keys_saved;
        $("whatsappLimit").textContent = data.monthly_limit;
        $("whatsappVerify").textContent = data.verify_token;
        $("whatsappStatus").textContent = !data.keys_saved ? "Your WhatsApp keys are not saved yet; the steps are below."
            : !data.on ? "WhatsApp is off." : data.linked ? `On. Number ending ${data.number_end} linked; ${data.sent_this_month} of ${data.monthly_limit} free replies used this month.`
            : "On. No number linked yet.";
        $("whatsappPushForm").classList.toggle("d-none", !data.on || !data.linked);
        $("whatsappPushOn").checked = data.push_hour !== null;
        if (data.push_hour !== null) $("whatsappPushHour").value = String(data.push_hour);
        if (data.code) say(`From your phone, send this to your WhatsApp business number within ${data.code_minutes} minutes: link ${data.code}`, "info");
    }

    function act(action, button, extra) {
        button.disabled = true;
        Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify({ action, ...extra }) })
            .then(data => { say("", ""); render(data); if (action === "unlink") say("Unlinked.", "success");
                if (action === "push") say(data.push_hour === null ? "Briefing off." : `Briefing on, at ${String(data.push_hour).padStart(2, "0")}:00.`, "success"); })
            .catch(error => say(error.message, "danger"))
            .finally(() => { button.disabled = false; });
    }

    Alfred.fetchJSON(URL).then(render).catch(error => say(error.message, "danger"));
    $("whatsappSwitch").addEventListener("click", event => act("switch", event.currentTarget, { on: !event.currentTarget.dataset.on }));
    $("whatsappPushForm").addEventListener("submit", event => {
        event.preventDefault();
        act("push", event.submitter || $("whatsappPushForm").querySelector("button"), { hour: $("whatsappPushOn").checked ? Number($("whatsappPushHour").value) : null });
    });
    $("whatsappCode").addEventListener("click", event => act("code", event.currentTarget));
    $("whatsappUnlink").addEventListener("click", event => {
        if (window.confirm("Unlink your WhatsApp number? It gets no more answers.")) act("unlink", event.currentTarget);
    });
})();
