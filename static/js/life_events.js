/* Life events (3.0) on the Savings goals tab. The person writes everything; the server adds up and compares with their goal. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/events/";
    let data = null, editing = null;
    const say = text => { $("eventStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const button = (act, id, label, about, extra = "") => `<button type="button" class="btn btn-sm btn-outline-secondary" data-event="${act}" data-id="${esc(id)}" ${extra} aria-label="${label}: ${esc(about)}">${label}</button>`;
    const left = days => days > 1 ? `in ${days} days` : days === 1 ? "tomorrow" : days === 0 ? "today" : "past";
    const adder = (row, action, fields, label) => `<form class="row g-2 mb-3" data-add="${action}" data-id="${esc(row.id)}">${fields}<div class="col-auto d-flex align-items-end"><button type="submit" class="btn btn-sm btn-outline-primary">${label}</button></div></form>`;
    const field = (row, name, label, more, width = "col") => `<div class="${width}"><label class="form-label small mb-1" for="${name}-${esc(row.id)}">${label}</label><input class="form-control form-control-sm" id="${name}-${esc(row.id)}" name="${name}" ${more}></div>`;

    function render(next) {
        data = next;
        const open = new Set([...document.querySelectorAll("#eventList details[open]")].map(box => box.dataset.keep));
        Alfred.setHTMLIfChanged("eventList", data.events.map(row => `<article class="border-bottom pb-3 mb-3" aria-label="${esc(row.name)}">
            <h3 class="h6 mb-1">${esc(row.name)} <span class="chip-neutral">${esc(row.kind_text)}</span></h3>
            <p class="small mb-1">${row.on ? `${day(row.on)}, ${left(row.days)}` : "No date yet"} · ${row.total ? `Costs ${esc(row.total)}` : "No costs added up yet"}${row.unknown.length ? ` · Not known: ${esc(row.unknown.join(", "))}` : ""}${row.steps.length ? ` · ${row.steps.filter(step => step.done).length} of ${row.steps.length} done` : ""}</p>
            ${row.saving ? `<p class="mb-1">${esc(row.saving)}</p>` : ""}
            <details class="my-2" data-keep="${esc(row.id)}" ${open.has(row.id) ? "open" : ""}><summary>Costs and things to do</summary>
                <h4 class="h6 mt-3">Costs</h4>
                <ul class="home-attention-list mb-2">${row.costs.map(cost => `<li><span>${esc(cost.name)}: <strong>${esc(cost.text)}</strong></span><span class="ms-auto">${button("remove_cost", row.id, "Remove", cost.name, `data-line="${esc(cost.id)}"`)}</span></li>`).join("") || "<li>None yet.</li>"}</ul>
                ${adder(row, "add_cost", field(row, "name", "Cost", 'maxlength="80" required', "col-sm-6") + field(row, "amount", "Amount, if you know it", 'inputmode="decimal"', "col-sm-4"), "Add cost")}
                <h4 class="h6">Things to do</h4>
                <ul class="home-attention-list mb-2">${row.steps.map(step => `<li><span class="form-check mb-0"><input class="form-check-input" type="checkbox" id="step-${esc(step.id)}" data-step="${esc(step.id)}" data-id="${esc(row.id)}" ${step.done ? "checked" : ""}><label class="form-check-label" for="step-${esc(step.id)}">${esc(step.text)}</label></span><span class="ms-auto">${button("remove_step", row.id, "Remove", step.text, `data-line="${esc(step.id)}"`)}</span></li>`).join("") || "<li>None yet.</li>"}</ul>
                ${adder(row, "add_step", field(row, "text", "Thing to do", 'maxlength="160" required', "col-sm-10"), "Add")}
            </details>
            <div class="d-flex flex-wrap gap-1">${button("edit", row.id, "Change", row.name)}${button("remove_event", row.id, "Remove", row.name)}</div></article>`).join("") || '<p class="small">Nothing here yet.</p>');
        const chosen = $("eventGoal").value;
        Alfred.setHTMLIfChanged("eventGoal", `<option value="">None</option>${data.goals.map(goal => `<option value="${esc(goal.id)}">${esc(goal.name)}</option>`).join("")}`);
        $("eventGoal").value = data.goals.some(goal => goal.id === chosen) ? chosen : "";
    }
    const load = async () => { render(await Alfred.fetchJSON(API)); say(""); };
    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})}));
            say(done);
            return true;
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
            $("eventStatus").scrollIntoView({block: "center"});
            return false;
        }
    }
    const values = form => Object.fromEntries(new FormData(form));
    function edit(row) {
        const form = $("eventForm");
        editing = row?.id ?? null;
        form.reset();
        if (row) [...form.elements].forEach(input => { if (input.name) input.value = row[input.name] ?? ""; });
        if ($("eventGoal").selectedIndex < 0) $("eventGoal").value = "";  // the linked goal is gone
        $("eventSummary").textContent = row ? `Change ${row.name}` : "Add an event";
        $("eventBox").open = Boolean(row);
        if (row) $("eventName").focus();
    }
    $("eventForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save_event", {...values(event.target), ...(editing && {id: editing})}, "Saved.")) edit(null);
    });
    $("eventBox").addEventListener("toggle", () => { if ($("eventBox").open) load().catch(error => say(error.message)); });  // a goal may have been added above since
    $("eventList").addEventListener("submit", async event => {
        event.preventDefault();
        const form = event.target, {add, id} = form.dataset, first = form.elements[0].id;
        if (await send(add, {id, ...values(form)}, "Added.")) $(first)?.focus();
    });
    $("eventList").addEventListener("change", async event => {
        const box = event.target.closest("[data-step]");
        if (!box) return;
        const wanted = box.checked;
        if (await send("set_step", {id: box.dataset.id, step: box.dataset.step, done: wanted}, wanted ? "Done." : "Not done.")) $(`step-${box.dataset.step}`)?.focus();
        else if (box.isConnected) box.checked = !wanted;
    });
    $("eventList").addEventListener("click", async event => {
        const target = event.target.closest("button[data-event]");
        if (!target || !data) return;
        const {event: act, id, line} = target.dataset;
        if (act === "edit") return edit(data.events.find(row => row.id === id));
        if (!target.dataset.sure) { target.dataset.sure = "1"; target.textContent = "Really remove?"; return; }
        if (await send(act, {id, ...(line && {[act === "remove_cost" ? "cost" : "step"]: line})}, "Removed.") && act === "remove_event" && editing === id) edit(null);
    });
    load().catch(error => say(error.message || "Your events could not be opened."));
    window.addEventListener("pageshow", event => { if (event.persisted) load().catch(error => say(error.message)); });  // Back shows the kept page: read the list again
});
