/* Household (3.0): things and where they are, what ends when, money lent, the emergency card and the scam check.
   Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/household/";
    let data = null, editing = {thing: null, money: null}, repaying = null;
    const say = text => { $("householdStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const left = days => days < 0 ? `${-days} day${days === -1 ? "" : "s"} ago` : days === 0 ? "today" : days > 730 ? `in ${Math.floor(days / 365.25)} years` : days > 90 ? `in ${Math.floor(days / 30.44)} months` : `in ${days} day${days === 1 ? "" : "s"}`;
    const button = (act, id, label, about) => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-id="${esc(id)}" aria-label="${label} ${esc(about)}">${label}</button>`;

    function things() {
        const wanted = $("thingsFind").value.trim().toLowerCase();
        const rows = data.things.filter(row => !wanted || `${row.name} ${row.place} ${row.note}`.toLowerCase().includes(wanted));
        Alfred.setHTMLIfChanged("householdThings", rows.map(row => `<li><span><strong>${esc(row.name)}</strong>${row.place ? `: ${esc(row.place)}` : ""}
            <br><small>${[row.bought_on && `Bought ${day(row.bought_on)}`, row.ends_on && `${row.ending === "warranty" ? "Warranty ends" : "Expires"} ${day(row.ends_on)}`, esc(row.note)].filter(Boolean).join(" · ")}</small></span>
            <span class="ms-auto d-flex gap-1">${button("edit-thing", row.id, "Change", row.name)}${button("remove-thing", row.id, "Remove", row.name)}</span></li>`).join("")
            || `<li>${wanted ? "Nothing matches." : "Nothing saved yet."}</li>`);
    }

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("householdEndings", data.endings.map(row => `<li><span><strong>${esc(row.name)}</strong><br><small>${row.days < 0 && row.what === "Expires" ? "Expired" : esc(row.what)} ${day(row.on)}, ${left(row.days)}</small></span>
            ${row.days < 0 ? '<span class="status-pill status-high ms-auto">Ended</span>' : row.days <= 30 ? '<span class="status-pill status-guarded ms-auto">Soon</span>' : ""}</li>`).join("") || "<li>No dates saved yet.</li>");
        things();
        $("iouTotals").textContent = data.totals.map(row => `${row.direction === "lent" ? "Owed to you" : "You owe"}: ${row.text}.`).join(" ");
        Alfred.setHTMLIfChanged("householdMoney", data.money.map(row => {
            const open = Number(row.left) > 0;
            return `<li><span><strong>${esc(row.person)}</strong> ${open ? (row.direction === "lent" ? "owes you" : "is owed") : "settled"} ${open ? esc(row.left_text) : ""}
            <br><small>${row.direction === "lent" ? "Lent" : "Borrowed"} ${esc(row.amount_text)} on ${day(row.given_on)}${row.due_on ? ` · return by ${day(row.due_on)}` : ""}${row.note ? ` · ${esc(row.note)}` : ""}</small></span>
            <span class="ms-auto d-flex gap-1">${open ? button("repay", row.id, "Paid back", row.person) : ""}${button("edit-money", row.id, "Change", row.person)}${button("remove-money", row.id, "Remove", row.person)}</span></li>`;
        }).join("") || "<li>Nothing lent or borrowed.</li>");
        if (!$("cardForm").contains(document.activeElement)) fill($("cardForm"), data.card);
    }

    const fill = (form, row) => [...form.elements].forEach(field => { if (field.name) field.value = row[field.name] ?? ""; });
    const values = form => Object.fromEntries(new FormData(form));
    const load = async () => { render(await Alfred.fetchJSON(API)); say(""); };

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

    function edit(kind, row) {
        const form = $(`${kind}Form`);
        editing[kind] = row?.id ?? null;
        if (row) fill(form, row); else form.reset();
        if (kind === "money" && !row) $("moneyGiven").valueAsDate = today();
        $(`${kind}Summary`).textContent = row ? `Change ${row.name || row.person}` : kind === "thing" ? "Add a thing or paper" : "Add money lent or borrowed";
        $(`${kind}Box`).open = Boolean(row);
        if (row) form.elements[0].focus();
    }
    const today = () => { const now = new Date(); return new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())); };

    for (const kind of ["thing", "money"]) $(`${kind}Form`).addEventListener("submit", async event => {
        event.preventDefault();
        const fields = values(event.target);
        if (editing[kind]) fields.id = editing[kind];
        if (await send(`save_${kind}`, fields, "Saved.")) edit(kind, null);
    });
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
        const {act, id} = target.dataset, row = [...data.things, ...data.money].find(item => item.id === id);
        if (!row) return;
        if (act === "edit-thing") edit("thing", row);
        else if (act === "edit-money") edit("money", row);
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
});
