/* Household (3.0): things and where they are, what ends when, subscriptions, insurance, money lent, the emergency card and the scam check.
   Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/household/";
    let data = null, editing = {thing: null, money: null, membership: null, policy: null}, repaying = null, preview = null;
    const say = text => { $("householdStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const left = days => days < 0 ? `${-days} day${days === -1 ? "" : "s"} ago` : days === 0 ? "today" : days > 730 ? `in ${Math.floor(days / 365.25)} years` : days > 90 ? `in ${Math.floor(days / 30.44)} months` : `in ${days} day${days === 1 ? "" : "s"}`;
    const button = (act, id, label, about) => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-id="${esc(id)}" aria-label="${label} ${esc(about)}">${label}</button>`;

    function things() {
        const wanted = $("thingsFind").value.trim().toLowerCase();
        const rows = data.things.filter(row => !wanted || `${row.name} ${row.place} ${row.note} ${row.brand} ${row.model} ${row.serial}`.toLowerCase().includes(wanted));
        Alfred.setHTMLIfChanged("householdThings", rows.map(row => `<li><span><strong>${esc(row.name)}</strong>${row.place ? `: ${esc(row.place)}` : ""}
            <br><small>${[esc([row.brand, row.model].filter(Boolean).join(" ")), row.serial && `Serial ${esc(row.serial)}`, row.price && esc(row.price_text), row.bought_on && `Bought ${day(row.bought_on)}`, row.ends_on && `${row.ending === "warranty" ? "Warranty ends" : "Expires"} ${day(row.ends_on)}`, row.document && `<a href="/documents/">${esc(row.document_text)}</a>`, esc(row.note)].filter(Boolean).join(" · ")}</small></span>
            <span class="ms-auto d-flex gap-1">${button("edit-thing", row.id, "Change", row.name)}${button("remove-thing", row.id, "Remove", row.name)}</span></li>`).join("")
            || `<li>${wanted ? "Nothing matches." : "Nothing saved yet."}</li>`);
    }

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("householdEndings", data.endings.map(row => `<li><span><strong>${esc(row.name)}</strong><br><small>${row.days < 0 && row.what !== "Warranty" ? (row.what === "Expires" ? "Expired" : "Ended") : esc(row.what)} ${day(row.on)}, ${left(row.days)}</small></span>
            ${row.days < 0 ? '<span class="status-pill status-high ms-auto">Ended</span>' : row.days <= 30 ? '<span class="status-pill status-guarded ms-auto">Soon</span>' : ""}</li>`).join("") || "<li>No dates saved yet.</li>");
        things();
        Alfred.setHTMLIfChanged("thingDocument", `<option value="">None</option>${data.documents.map(row => `<option value="${esc(row.id)}">${esc(row.name)}</option>`).join("")}`);
        Alfred.setHTMLIfChanged("memberList", data.memberships.map(row => `<li><span><strong>${esc(row.name)}</strong>${row.cost ? `: ${esc(row.cost_text)}` : ""}${row.used === "no" ? ' <span class="status-pill status-guarded">Not used</span>' : ""}
            <br><small>${[esc(row.kind_text), row.next_on ? `${row.every === "0" ? "Ends" : "Next renewal"} ${day(row.next_on)}` : "Date not known", row.every !== "0" && esc(row.every_text), row.cancel_at && `Cancel at: ${/^https:\/\//.test(row.cancel_at) ? `<a href="${esc(row.cancel_at)}" target="_blank" rel="noopener noreferrer">${esc(row.cancel_at)}</a>` : esc(row.cancel_at)}`, esc(row.note)].filter(Boolean).join(" · ")}</small></span>
            <span class="ms-auto d-flex gap-1">${button("edit-membership", row.id, "Change", row.name)}${button("remove-membership", row.id, "Remove", row.name)}</span></li>`).join("") || "<li>Nothing saved yet.</li>");
        $("memberYearly").textContent = data.memberships_yearly;
        Alfred.setHTMLIfChanged("policyList", data.policies.map(row => `<li><span><strong>${esc(row.name)}</strong>${row.cover ? `: ${esc(row.cover_text)}` : ""}
            <br><small>${[row.covered_text ? `Covers ${esc(row.covered_text)}` : "Who is covered is not known", row.premium && `Premium ${esc(row.premium_text)}`, row.renews_on ? `${row.ended ? "Was due to renew" : "Renews"} ${day(row.renews_on)}` : "Renewal date not known", `Nominee: ${esc(row.nominee_text)}`].filter(Boolean).join(" · ")}</small></span>
            <span class="ms-auto d-flex gap-1">${button("edit-policy", row.id, "Change", row.name)}${button("remove-policy", row.id, "Remove", row.name)}</span></li>`).join("") || "<li>No policy saved yet.</li>");
        if (!$("policyForm").contains(document.activeElement)) Alfred.setHTMLIfChanged("policyPeople", data.people.map(row => `<label class="d-flex gap-2"><input class="form-check-input" type="checkbox" data-covered value="${esc(row.id)}"><span>${esc(row.name)}</span></label>`).join(""));
        const found = {gap: ["status-guarded", "Look at this"], ok: ["status-good", "Fine"], unknown: ["status-guarded", "Not known"]};
        Alfred.setHTMLIfChanged("policyCheckup", data.checkup.map(row => `<li class="flex-wrap"><span><strong>${esc(row.title)}</strong><br>${esc(row.text)}${row.steps.map(step => `<br><small>${esc(step)}</small>`).join("")}</span>
            <span class="status-pill ${found[row.state][0]} ms-auto">${found[row.state][1]}</span></li>`).join(""));
        Alfred.setHTMLIfChanged("policyRule", `${esc(data.rule.text)} Source: <a href="${esc(data.rule.url)}" target="_blank" rel="noopener noreferrer">${esc(data.rule.source)}</a>, read on ${day(data.rule.read_on)}.`);
        $("memberSuggest").hidden = !data.suggestions.length;
        Alfred.setHTMLIfChanged("memberSuggestions", data.suggestions.map(row => `<li><span><strong>${esc(row.name)}</strong><br><small>${esc(row.text)}</small></span>
            <span class="ms-auto">${button("suggest", row.charge, "Check and add", row.name)}</span></li>`).join(""));
        $("iouTotals").textContent = data.totals.map(row => `${row.direction === "lent" ? "Owed to you" : "You owe"}: ${row.text}.`).join(" ");
        Alfred.setHTMLIfChanged("householdMoney", data.money.map(row => {
            const open = Number(row.left) > 0;
            return `<li><span><strong>${esc(row.person)}</strong> ${open ? (row.direction === "lent" ? "owes you" : "is owed") : "settled"} ${open ? esc(row.left_text) : ""}
            <br><small>${row.direction === "lent" ? "Lent" : "Borrowed"} ${esc(row.amount_text)} on ${day(row.given_on)}${row.due_on ? ` · return by ${day(row.due_on)}` : ""}${row.note ? ` · ${esc(row.note)}` : ""}</small></span>
            <span class="ms-auto d-flex gap-1">${open ? button("repay", row.id, "Paid back", row.person) : ""}${button("edit-money", row.id, "Change", row.person)}${button("remove-money", row.id, "Remove", row.person)}</span></li>`;
        }).join("") || "<li>Nothing lent or borrowed.</li>");
        if (!$("cardForm").contains(document.activeElement)) fill($("cardForm"), data.card);
    }

    const fill = (form, row) => [...form.elements].forEach(field => { if (field.name) field.value = row[field.name] || field.dataset.start || ""; });  // a price not known yet keeps the usual currency ready
    const values = form => Object.fromEntries(new FormData(form));
    const load = async () => { render(await Alfred.fetchJSON(API)); say(""); };

    async function send(action, fields, done, revision = data.revision) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision})}));
            say(done);
            return true;
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
            return false;
        }
    }

    function edit(kind, row) {
        const form = $(`${kind}Form`);
        editing[kind] = row?.id ?? null;
        if (row) fill(form, row); else form.reset();
        if (form.elements.charge && !row) form.elements.charge.value = "";  // reset() leaves a hidden field as it is
        if (kind === "policy") document.querySelectorAll("[data-covered]").forEach(box => { box.checked = Boolean(row?.covered.includes(box.value)); });
        if (kind === "money" && !row) $("moneyGiven").valueAsDate = today();
        $(`${kind}Summary`).textContent = row ? `Change ${row.name || row.person}` : {thing: "Add a thing or paper", money: "Add money lent or borrowed", membership: "Add a subscription or membership", policy: "Add a policy"}[kind];
        $(`${kind}Box`).open = Boolean(row);
        if (row) form.elements[0].focus();
    }
    const today = () => { const now = new Date(); return new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())); };

    for (const kind of ["thing", "money", "membership", "policy"]) $(`${kind}Form`).addEventListener("submit", async event => {
        event.preventDefault();
        const fields = values(event.target);
        if (kind === "policy") fields.covered = [...document.querySelectorAll("[data-covered]:checked")].map(box => box.value);
        if (editing[kind]) fields.id = editing[kind];
        if (await send(`save_${kind}`, fields, "Saved.")) edit(kind, null);
    });
    // CSV: the server reads the file and saves nothing; only the ticked rows go back to be added.
    $("importForm").addEventListener("submit", async event => {
        event.preventDefault();
        const body = new FormData();
        body.append("file", $("importFile").files[0]);
        try { preview = await Alfred.fetchJSON(`${API}import/`, {method: "POST", body}); }
        catch (error) { $("importRows").hidden = true; say(error.message || "The file could not be read."); $("householdStatus").scrollIntoView({block: "center"}); return; }
        const {counts} = preview, words = {new: "", there: "Already in your list", twice: "Twice in this file", bad: "Cannot be used"};
        $("importCounts").textContent = `${counts.new} new, ${counts.there} already in your list, ${counts.twice} twice in the file, ${counts.bad} cannot be used. Nothing is added yet.`;
        Alfred.setHTML($("importList"), preview.rows.map((row, index) => {
            const f = row.fields, about = f ? [f.place, f.brand, f.model, f.serial && `Serial ${f.serial}`, f.price && `${f.price} ${f.currency}`, f.bought_on && `Bought ${day(f.bought_on)}`,
                f.ends_on && `${f.ending === "warranty" ? "Warranty ends" : "Expires"} ${day(f.ends_on)}`, f.note].filter(Boolean).join(" · ") : row.why;
            return `<li><label class="d-flex gap-2 w-100"><input class="form-check-input flex-shrink-0" type="checkbox" data-row="${index}"${row.state === "new" ? " checked" : ""}${f ? "" : " disabled"}>
                <span><strong>${esc(row.name || "No name")}</strong> <small>row ${row.row}</small>${words[row.state] ? ` <span class="status-pill ${row.state === "bad" ? "status-high" : "status-guarded"}">${words[row.state]}</span>` : ""}<br><small>${esc(about)}</small></span></label></li>`;
        }).join(""));
        $("importRows").hidden = false; $("importCounts").focus();
    });
    $("importRows").addEventListener("submit", async event => {
        event.preventDefault();
        const rows = [...document.querySelectorAll("[data-row]:checked")].map(box => preview.rows[box.dataset.row].fields);
        if (await send("import_things", {rows}, `${rows.length} added.`, preview.revision)) { $("importRows").hidden = true; $("importForm").reset(); $("importBox").open = false; }
        $("householdStatus").scrollIntoView({block: "center"});
    });
    $("importCancel").addEventListener("click", () => { $("importRows").hidden = true; });
    $("cardForm").addEventListener("submit", event => { event.preventDefault(); send("save_card", values(event.target), "Emergency card saved."); });
    $("repayForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("repay_money", {...values(event.target), id: repaying}, "Payment saved.")) $("repayForm").hidden = true;
    });
    $("repayCancel").addEventListener("click", () => { $("repayForm").hidden = true; });
    $("thingsFind").addEventListener("input", things);

    document.addEventListener("click", event => {
        const target = event.target.closest("[data-act]");
        if (!target || !data) return;
        const {act, id} = target.dataset;
        if (act === "suggest") {
            const found = data.suggestions.find(item => item.charge === id);
            edit("membership", found);  // no id: this fills the form, and saving it is the person's own step
            $("membershipSummary").textContent = `Add ${found.name}`;
            return;
        }
        const row = [...data.things, ...data.money, ...data.memberships, ...data.policies].find(item => item.id === id);
        if (!row) return;
        if (act === "edit-thing") edit("thing", row);
        else if (act === "edit-money") edit("money", row);
        else if (act === "edit-membership") edit("membership", row);
        else if (act === "edit-policy") edit("policy", row);
        else if (act === "repay") {
            repaying = id;
            $("repayWho").textContent = `${row.person}: ${row.left_text} still open.`;
            $("repayAmount").value = row.left; $("repayOn").valueAsDate = today();
            $("repayForm").hidden = false; $("repayAmount").focus();
        } else if (target.dataset.sure) send(act.replace("-", "_"), {id}, "Removed.");
        else { target.dataset.sure = "1"; target.textContent = "Really remove?"; target.setAttribute("aria-label", `Really remove ${row.name || row.person}?`); }
    });

    $("scamForm").addEventListener("submit", async event => {
        event.preventDefault();
        const box = $("scamResult");
        try {
            const result = await Alfred.fetchJSON("/api/ai/scam-check/", {method: "POST", body: JSON.stringify({text: $("scamText").value})});
            const tone = {high: "danger", some: "warning", none: "secondary"}[result.level];
            Alfred.setHTML(box, `<div class="alert alert-${tone} mb-2"><strong>${esc(result.summary)}</strong></div>
                <ul class="mb-2">${result.signs.map(sign => `<li><strong>${esc(sign.title)}.</strong> ${esc(sign.why)}</li>`).join("")}</ul>
                ${result.report.map(row => `<a class="btn btn-sm btn-outline-primary me-1 mb-1" href="${esc(row.url)}" target="_blank" rel="noopener noreferrer">${esc(row.label)}</a>`).join("")}`);
        } catch (error) { box.textContent = error.message || "It could not be checked."; }
    });

    edit("money", null);
    load().catch(error => say(error.message || "Your list could not be opened."));
    window.addEventListener("pageshow", event => { if (event.persisted) load().catch(error => say(error.message)); });  // Back shows the kept page: read the list again
});
