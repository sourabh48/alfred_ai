// Recommendations > Decide with your own figures (L3-DECIDE): options side by side, what was chosen and how it turned out.
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? "")), API = "/api/ai/decisions/";
    if (!$("decisions")) return;
    let data = null;
    const say = text => { $("decisionStatus").textContent = text; };
    const day = iso => new Date(iso.length === 10 ? `${iso}T00:00` : iso).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const list = (title, items, tag = "ul") => items.length ? `<h4 class="h6 mt-3 mb-1">${title}</h4><${tag} class="mb-0">${items.map(item => `<li>${item}</li>`).join("")}</${tag}>` : "";
    const button = (act, label, about, tone = "outline-secondary", extra = "") => `<button type="button" class="btn btn-sm btn-${tone}" data-decision="${act}" ${extra} aria-label="${label}: ${esc(about)}">${label}</button>`;
    const chosen = row => row.card.options.find(option => option.key === row.choice)?.title;

    function option(row, item) {
        const best = item.key === row.card.recommended, mine = item.key === row.choice;
        const facts = [["Cost", item.cost], ["Time", item.time], ["Risk", item.risk], ["Free money left", item.left], ["Can it be undone?", item.undo]];
        return `<div class="col"><div class="mini-card h-100 d-flex flex-column">
            <h4 class="h6 mb-1">${esc(item.title)}</h4>
            <p class="mb-1">${best ? '<span class="status-pill status-good">Suits your figures best</span>' : ""} ${mine ? '<span class="chip-neutral">Your choice</span>' : ""}</p>
            <dl class="small mb-2">${facts.map(([name, value]) => `<dt>${name}</dt><dd class="mb-1">${esc(value)}</dd>`).join("")}</dl>
            ${mine ? "" : `<div class="mt-auto">${button("choose", "Choose this", item.title, best ? "primary" : "outline-secondary", `data-option="${esc(item.key)}"`)}</div>`}</div></div>`;
    }

    function open(row) {
        const card = row.card, about = card.question;
        return `<article class="surface-card mb-3" data-card="${esc(row.id)}">
            <h3 class="h5 mb-1">${esc(about)}</h3>
            <p class="muted small mb-2">Worked out on ${day(row.made_at)}${row.choice ? `. You chose "${esc(chosen(row))}" on ${day(row.chosen_on)}` : ""}.</p>
            ${row.changed.length ? `<div class="alert alert-warning py-2"><strong>Out of date.</strong> Changed since: ${esc(row.changed.join(", "))}. ${button("recalculate", "Work it out again", about)}</div>` : ""}
            <p class="fw-semibold mb-2">${esc(card.recommendation)}</p>
            <div class="row row-cols-1 row-cols-md-2 row-cols-xl-${card.options.length > 3 ? 4 : 3} g-2">${card.options.map(item => option(row, item)).join("")}</div>
            ${list("What ALFRED does not know", card.missing.map(esc))}${list("Check before you decide", card.verify.map(esc))}
            <details class="mt-3"><summary>How this was worked out</summary>
                ${list("Figures used", card.inputs.map(item => `${esc(item.name)}: <strong>${esc(item.value ?? "not set")}</strong>. <a href="${esc(item.url)}">${esc(item.from)}</a>`))}
                ${list("The sums", card.calculation.map(esc), "ol")}${list("What ALFRED assumed", card.assumptions.map(esc))}</details>
            ${row.choice ? `<form class="row g-2 align-items-end mt-2" data-outcome><div class="col-md-8"><label class="form-label" for="outcome-${esc(row.id)}">How did it turn out? (optional)</label>
                <input class="form-control" id="outcome-${esc(row.id)}" name="outcome" maxlength="300" autocomplete="off"></div><div class="col-md-4"><button class="btn btn-primary" type="submit">Mark as done</button></div></form>` : ""}
            <div class="d-flex flex-wrap gap-1 mt-3">${row.state === "open" ? button("acknowledge", "Got it", about) : ""}${row.choice ? "" : button("dismiss", "Not for me", about)}${button("remove", "Remove", about)}</div></article>`;
    }

    function past(row) {
        const state = row.replaced_by ? "Worked out again later" : row.state === "done" ? `Done on ${day(row.done_on)}` : "You said it was not for you";
        return `<li class="insight-item" data-card="${esc(row.id)}"><strong>${esc(row.card.question)}</strong>
            <br><small>${day(row.made_at)} · ${state}</small><br>ALFRED said: ${esc(row.card.recommendation)}
            ${row.choice ? `<br>You chose: ${esc(chosen(row))}.` : ""}${row.outcome ? `<br>How it turned out: ${esc(row.outcome)}` : ""}
            <div class="mt-2">${button("remove", "Remove", row.card.question)}</div></li>`;
    }

    function render(next) {
        data = next;
        const live = data.cards.filter(row => !row.replaced_by && (row.state === "open" || row.state === "seen")), old = data.cards.filter(row => !live.includes(row));
        const loan = $("prepayLoan"), picked = loan.value;
        loan.replaceChildren(new Option("The one with the highest interest", ""), ...data.loans.map(row => new Option(row.name[0].toUpperCase() + row.name.slice(1), row.id)));
        loan.value = data.loans.some(row => row.id === picked) ? picked : "";
        Alfred.setHTMLIfChanged("decisionCards", live.map(open).join(""));
        $("decisionHistory").hidden = !old.length;
        $("decisionHistoryTitle").textContent = `Earlier decisions (${old.length})`;
        Alfred.setHTMLIfChanged("decisionPast", old.map(past).join(""));
    }

    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data?.revision ?? 0})}));
            say(done);
            return true;
        } catch (error) {
            if (error.status === 409) await Alfred.fetchJSON(API).then(render).catch(() => {});
            say(error.message || "Nothing was changed.");
            return false;
        }
    }

    for (const id of ["affordForm", "prepayForm", "debtsForm", "splitForm"]) $(id).addEventListener("submit", async event => {
        event.preventDefault();
        const form = event.target;
        if (!await send("ask", {kind: form.dataset.kind, ...Object.fromEntries(new FormData(form))}, "Worked out below. Nothing was paid or changed.")) return;
        form.reset();
        const title = document.querySelector("#decisionCards h3");
        title.tabIndex = -1; title.focus();
    });
    $("decisions").addEventListener("submit", event => {
        if (!event.target.matches("[data-outcome]")) return;
        event.preventDefault();
        send("done", {id: event.target.closest("[data-card]").dataset.card, outcome: new FormData(event.target).get("outcome")}, "Kept under Earlier decisions.");
    });
    $("decisions").addEventListener("click", event => {
        const target = event.target.closest("[data-decision]");
        if (!target || !data) return;
        const act = target.dataset.decision, fields = {id: target.closest("[data-card]").dataset.card};
        if (act === "remove" && !target.dataset.sure) {
            target.dataset.sure = "1"; target.textContent = "Really remove?"; target.removeAttribute("aria-label");
            return;
        }
        if (act === "choose") fields.option = target.dataset.option;
        send(act, fields, {choose: "Your choice is saved. ALFRED does nothing with it.", acknowledge: "Marked as seen.", dismiss: "Moved to Earlier decisions.",
                           recalculate: "Worked out again from today's records.", remove: "Removed."}[act]);
    });
    Alfred.fetchJSON(API).then(render).catch(error => say(error.message || "Your decisions could not be opened."));
});
