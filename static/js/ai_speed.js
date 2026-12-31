// Settings > AI speed (AI speed plan S1/S2): measured speed per local model, and the speed test's suggestions to approve.
document.addEventListener("DOMContentLoaded", () => {
    const card = document.getElementById("settingsAiSpeed");
    if (!card) return;
    const e = Alfred.escapeHtml, url = "/api/settings/ai-speed/";
    const status = document.getElementById("aiSpeedStatus"), feedback = document.getElementById("aiSpeedFeedback");
    const test = document.getElementById("aiSpeedTest");
    const ROLE = { quick: "Quick model (short questions)", main: "Main model (answers, records, documents)", deep: "Deep model (hard questions)" };
    const seconds = ms => ms == null ? "unknown" : `${(ms / 1000).toFixed(1)} s`;
    const share = g => g == null ? "unknown" : `${Math.round(g * 100)}%`;
    let timer = null;

    function render(data) {
        const models = Object.entries(data.models || {});
        status.textContent = models.length ? `${models.length} models measured.` : "No answers measured yet. Ask ALFRED something, then reload.";
        document.getElementById("aiSpeedAlerts").innerHTML = (data.alerts || []).map(a =>
            `<li>${e(a.model)} is answering slower than usual: ${e(a.tokens_per_second)} tokens a second against ${e(a.baseline)}.</li>`).join("");
        document.getElementById("aiSpeedModelsWrap").hidden = !models.length;
        card.querySelector("#aiSpeedModels tbody").innerHTML = models.map(([name, m]) =>
            `<tr><th scope="row">${e(name)}</th><td>${e(m.calls)}</td><td>${m.tokens_per_second ?? "unknown"}</td><td>${seconds(m.first_token_ms)}</td><td>${share(m.gpu)}</td><td>${m.num_ctx ?? "unknown"}</td></tr>`).join("");
        document.getElementById("aiSpeedSlowest").innerHTML = (data.slowest_tasks || []).map(t =>
            `<li>${e(t.task)}: ${seconds(t.total_ms)} typical, ${e(t.calls)} answers</li>`).join("") || "<li>Nothing measured yet.</li>";
        card.querySelector("#aiSpeedTrend tbody").innerHTML = (data.trend || []).map(t =>
            `<tr><td>${e(t.week)}</td><td>${e(t.model)}</td><td>${t.tokens_per_second ?? "unknown"}</td></tr>`).join("");
        const advisor = data.advisor || {};
        document.getElementById("aiSpeedFlags").innerHTML = (advisor.flags || []).map(f => `<li>${e(f)}</li>`).join("");
        document.getElementById("aiSpeedProposals").innerHTML = Object.entries(advisor.proposals || {}).map(([role, p]) =>
            `<li class="mb-1">${e(ROLE[role] || role)}: <strong>${e(p.model)}</strong>, ${e(p.tokens_per_second)} tokens a second, context ${e(p.num_ctx)}
             ${data.can_manage && role !== "deep" ? `<button type="button" class="btn btn-outline-primary btn-sm ms-1" data-approve="${e(role)}">Use for the ${e(role)} model</button>` : ""}</li>`).join("")
            || (advisor.at ? "<li>No installed model met the speed needed for a suggestion.</li>" : "");
        test.hidden = !data.can_manage;
        test.disabled = !!advisor.running;
        test.textContent = advisor.running ? "Speed test running…" : "Run the speed test";
        clearTimeout(timer);
        timer = advisor.running ? setTimeout(load, 5000) : null;
    }

    async function load() {
        try { render(await Alfred.fetchJSON(url)); } catch (error) {
            status.textContent = error.message || "AI speed could not be loaded.";
            if (timer) timer = setTimeout(load, 15000);  // a test is running: keep asking
        }
    }

    async function send(body, done) {
        feedback.textContent = "Working…";
        try {
            render(await Alfred.fetchJSON(url, { method: "POST", body: JSON.stringify(body) }));
            feedback.textContent = done;
        } catch (error) {
            feedback.textContent = error.message || "Nothing was changed.";
        }
    }

    test.addEventListener("click", () => send({ action: "test" }, "The speed test started. Suggestions appear here when it ends."));
    card.addEventListener("click", event => {
        const role = event.target.closest("[data-approve]")?.dataset.approve;
        if (role) send({ action: "approve", role }, "Saved. The next answer uses it.");
    });
    load();
});
