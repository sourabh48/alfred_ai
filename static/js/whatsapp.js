// Settings > WhatsApp (ASSIST2-018): on/off, a one-time code links one number, unlink. Chat only: no pushes.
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
            : !data.on ? "WhatsApp is off." : data.limit_reached ? `This month's ${data.monthly_limit} free replies are used up, so ALFRED stays silent on WhatsApp until the 1st. Paid replies would need your approval; Telegram still works.`
            : data.linked ? `On. Number ending ${data.number_end} linked; ${data.sent_this_month} of ${data.monthly_limit} free replies used this month.`
            : "On. No number linked yet.";
        if (data.code) say(`From your phone, send this to your WhatsApp business number within ${data.code_minutes} minutes: link ${data.code}`, "info");
    }

    function act(action, button, extra) {
        button.disabled = true;
        Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify({ action, ...extra }) })
            .then(data => { say("", ""); render(data); if (action === "unlink") say("Unlinked.", "success"); })
            .catch(error => say(error.message, "danger"))
            .finally(() => { button.disabled = false; });
    }

    Alfred.fetchJSON(URL).then(render).catch(error => say(error.message, "danger"));
    $("whatsappSwitch").addEventListener("click", event => act("switch", event.currentTarget, { on: !event.currentTarget.dataset.on }));
    $("whatsappCode").addEventListener("click", event => act("code", event.currentTarget));
    $("whatsappUnlink").addEventListener("click", event => {
        if (window.confirm("Unlink your WhatsApp number? It gets no more answers.")) act("unlink", event.currentTarget);
    });
})();
