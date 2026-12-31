/* Loans > Credit cards > Points and rewards (L3-REWARDS): balances and rules the person typed, and which card gives most back.
   Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? "")), API = "/api/ai/card-rewards/";
    if (!$("cardRewards")) return;
    let data = null;
    const say = text => { $("rewardStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const values = form => Object.fromEntries(new FormData(form));

    function options(id, rows) {
        const chosen = $(id).value;
        Alfred.setHTMLIfChanged(id, rows.map(row => `<option value="${esc(row.id)}">${esc(row.name)}</option>`).join(""));
        if (rows.some(row => row.id === chosen)) $(id).value = chosen;
    }

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("rewardCards", data.cards.map(card => `<li class="flex-wrap"><span><strong>${esc(card.name)}</strong>${card.points ? `: ${esc(card.points)} points` : ""}
            <br><small>${card.points ? [`As of ${day(card.points_on)}`, card.worth_text ? `worth about ${esc(card.worth_text)} at ₹${esc(card.value)} each` : "worth not known", card.expires_on ? `${card.days < 0 ? "expired" : "expire"} ${day(card.expires_on)}` : "expiry not known"].join(" · ") : "Nothing saved for this card yet."}</small>
            ${card.rules.map(rule => `<br><small>${esc(rule.spend_text)}: ${esc(rule.text)}. Terms of ${day(rule.on)}.</small> <button type="button" class="btn btn-sm btn-outline-secondary" data-rule="${esc(rule.spend)}" data-card="${esc(card.id)}" aria-label="Remove the rule for ${esc(rule.spend_text)} on ${esc(card.name)}">Remove</button>`).join("")}</span>
            ${card.points && card.days !== null && card.days <= 30 ? `<span class="status-pill ${card.days < 0 ? "status-high" : "status-guarded"} ms-auto">${card.days < 0 ? "Expired" : "Expire soon"}</span>` : ""}</li>`).join("") || "<li>No rupee credit card yet. Add it under Bank accounts on the Spending page.</li>");
        options("pointsCard", data.cards); options("ruleCard", data.cards); options("ruleSpend", data.spends); options("compareSpend", data.spends);
        for (const id of ["rewardPointsBox", "rewardRuleBox", "rewardCompareBox"]) $(id).hidden = !data.cards.length;
    }

    const load = async () => render(await Alfred.fetchJSON(API));
    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})}));
            say(done);
            return true;
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
            return false;
        }
    }
    $("rewardPointsForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save_points", values(event.target), "Points saved.")) event.target.reset();
    });
    $("rewardRuleForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save_rule", values(event.target), "Rule saved.")) event.target.reset();
    });
    $("rewardCompareForm").addEventListener("submit", async event => {
        event.preventDefault();
        const box = $("rewardCompareResult");
        try {
            const found = await Alfred.fetchJSON(`${API}?${new URLSearchParams(new FormData(event.target))}`);
            Alfred.setHTML(box, `<p class="mb-2"><strong>${esc(found.text)}</strong> ${esc(found.reminder)}</p><ul class="home-attention-list mb-0">${found.cards.map(card => `<li class="flex-wrap"><span><strong>${esc(card.name)}</strong>${card.value_text ? `: ${esc(card.value_text)} back` : ""}
                ${card.steps ? `<br><small>${esc(card.steps)}</small>` : ""}${card.notes.map(note => `<br><small>${esc(note)}</small>`).join("")}</span>${card.best ? '<span class="status-pill status-good ms-auto">Most back</span>' : ""}</li>`).join("")}</ul>`);
        } catch (error) { box.textContent = error.message || "Your cards could not be compared."; }
    });
    $("rewardCards").addEventListener("click", event => {
        const target = event.target.closest("[data-rule]");
        if (!target) return;
        if (target.dataset.sure) send("remove_rule", {card: target.dataset.card, spend: target.dataset.rule}, "Rule removed.");
        else { target.dataset.sure = "1"; target.textContent = "Really remove?"; target.removeAttribute("aria-label"); }
    });
    load().catch(error => say(error.message || "Your points could not be opened."));
});
