/* Rights and safety (3.0): complaints and their letters, recalls, leaked passwords, schemes. ALFRED files and sends nothing. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/complaints/", form = $("complaintForm");
    let data = null, editing = null;
    const say = text => Alfred.setHTML($("rightsStatus"), text ? `<div class="alert alert-info py-2 mb-0">${esc(text)}</div>` : "");
    const day = value => new Date(`${value}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const button = (act, row, label) => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-id="${esc(row.id)}" aria-label="${esc(label)}: ${esc(row.item)}">${esc(label)}</button>`;

    const complaint = row => `<li class="d-block"><h3 class="h6 mb-1">${esc(row.item)}, ${esc(row.seller)}${row.closed ? " <span class=\"status-pill\">Closed</span>" : ""}</h3>
        <p class="mb-1" style="white-space: pre-wrap">${esc(row.problem)}</p>
        ${row.record.length ? `<p class="small mb-1">${row.record.map(esc).join(" ")}</p>` : ""}
        ${row.follow_on ? `<p class="small mb-1">Follow up on ${esc(day(row.follow_on))}.</p>` : ""}
        ${row.until ? `<p class="small mb-1">Two years from the day it went wrong ${row.late ? "ended" : "end"} on ${esc(day(row.until))}.</p>` : "<p class=\"small mb-1\">Add when it went wrong to see the two-year date.</p>"}
        ${row.missing.length ? `<details class="small mb-2"><summary>Evidence still to collect: ${row.missing.length}</summary><ul class="mb-0">${row.missing.map(label => `<li class="d-list-item">${esc(label)}</li>`).join("")}</ul></details>` : ""}
        <div class="d-flex flex-wrap gap-1">${button("edit", row, "Open")}${button("write_letter", row, row.letter ? "Write the letter again" : "Write a draft letter")}${row.letter ? `<a class="btn btn-sm btn-outline-secondary" href="/rights/letter/${encodeURIComponent(row.id)}/" target="_blank" rel="noopener" aria-label="Print the letter: ${esc(row.item)}">Print the letter</a>` : ""}${button("remove", row, "Remove")}</div></li>`;

    function render(next) {
        data = next;
        const chosen = $("complaintThing").value;
        Alfred.setHTMLIfChanged("complaintThing", `<option value="">Not in the list</option>${data.things.map(row => `<option value="${esc(row.id)}">${esc(row.name)}</option>`).join("")}`);
        $("complaintThing").value = chosen;
        if ($("complaintThing").selectedIndex < 0) $("complaintThing").value = "";
        const picked = $("recallThing").value;
        Alfred.setHTMLIfChanged("recallThing", `<option value="">Choose</option>${data.things.map(row => `<option value="${esc(row.id)}">${esc(row.name)}${row.brand ? ` (${esc([row.brand, row.model].filter(Boolean).join(" "))})` : ", no brand yet"}</option>`).join("")}`);
        $("recallThing").value = picked;
        Alfred.setHTML($("complaintList"), data.complaints.map(complaint).join("") || "<li>No complaints. Good.</li>");
    }

    function edit(row) {
        editing = row?.id ?? null;
        form.reset();
        if (row) {
            for (const name of ["item", "seller", "problem", "happened_on", "wish", "follow_on", "letter", "thing"]) form.elements.namedItem(name).value = row[name];
            if ($("complaintThing").selectedIndex < 0) $("complaintThing").value = "";
            form.querySelectorAll("[name=evidence]").forEach(box => { box.checked = row.evidence.includes(box.value); });
            $("complaintClosed").checked = row.closed;
        }
        $("complaintSummary").textContent = row ? "Change this complaint" : "Start a complaint";
    }

    const load = async () => render(await Alfred.fetchJSON(API));
    async function send(action, fields, done) {
        try { render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})})); say(done); return true; }
        catch (error) { if (error.status === 409) await load().catch(() => {}); say(error.message || "Nothing was changed."); return false; }
    }

    $("complaintThing").addEventListener("change", () => {
        const thing = data?.things.find(row => row.id === $("complaintThing").value);
        if (thing && !$("complaintItem").value) $("complaintItem").value = thing.name;
    });
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (!data) return;
        const fields = Object.fromEntries(["thing", "item", "seller", "problem", "happened_on", "wish", "follow_on", "letter"].map(name => [name, form.elements.namedItem(name).value]));
        fields.evidence = [...form.querySelectorAll("[name=evidence]:checked")].map(box => box.value);
        fields.closed = $("complaintClosed").checked;
        if (await send("save", editing ? {...fields, id: editing} : fields, "Saved.")) { edit(null); $("complaintBox").open = false; }
    });
    $("complaintCancel").addEventListener("click", () => { edit(null); $("complaintBox").open = false; });
    $("complaintList").addEventListener("click", async event => {
        const target = event.target.closest("[data-act]"), row = target && data.complaints.find(item => item.id === target.dataset.id);
        if (!row) return;
        const {act} = target.dataset, sure = act === "remove" ? "Really remove?" : act === "write_letter" && row.letter ? "Replace the letter?" : "";
        if (act === "edit") { edit(row); $("complaintBox").open = true; $("complaintItem").focus(); }
        else if (sure && !target.dataset.sure) { target.dataset.sure = "1"; target.textContent = sure; target.setAttribute("aria-label", `${sure} ${row.item}`); }
        else if (await send(act, {id: row.id}, act === "remove" ? "Removed." : "The draft is ready. Press Open to change it.") && editing === row.id) { edit(null); $("complaintBox").open = false; }
    });

    // One press, one answer: the button waits, and a failure is said in the same place.
    const ask = (formId, boxId, work) => $(formId).addEventListener("submit", async event => {
        event.preventDefault();
        const press = event.submitter || event.target.querySelector("[type=submit]"), box = $(boxId);
        press.disabled = true;
        try { Alfred.setHTML(box, await work()); }
        catch (error) { Alfred.setHTML(box, `<div class="alert alert-warning mb-0">${esc(error.message || "It could not be checked.")}</div>`); }
        finally { press.disabled = false; }
    });
    const post = (url, body) => Alfred.fetchJSON(url, {method: "POST", body: JSON.stringify(body)});
    const out = (url, text) => `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>`;

    ask("recallForm", "recallResult", async () => {
        const result = await post("/api/ai/recalls/", {thing: $("recallThing").value}), mine = result.notices.filter(row => row.yours).length;
        const found = result.count ? `${result.count} US notice${result.count === 1 ? "" : "s"} name${result.count === 1 ? "s" : ""} the brand ${result.sent}. ${mine ? `${mine} also name${mine === 1 ? "s" : ""} your model: read ${mine === 1 ? "it" : "them"} now.` : result.model_known ? "None names your model, but models can be written in another way." : "Add the model to your household list to compare it."}`
            : `The US list has no notice with the brand ${result.sent} in its title. That does not show that yours is safe.`;
        return `<div class="alert ${mine ? "alert-danger" : "alert-info"}">${esc(found)} <strong>${esc(result.india)}</strong></div><ul class="home-attention-list mb-2">${result.notices.map(row => `<li class="d-block">${row.yours ? "<span class=\"status-pill\">Names your model</span> " : ""}${out(row.url, row.title)}<p class="small mb-0">${esc([row.on && day(row.on), row.hazard, row.remedy && `What to do: ${row.remedy}`].filter(Boolean).join(". "))}</p></li>`).join("")}</ul>
            <p class="small mb-0">Source: ${esc(result.source)}, looked up on ${esc(day(result.read_on))}.${result.count > result.notices.length ? ` The ${result.notices.length} most important are shown.` : ""}</p>`;
    });

    ask("leakForm", "leakResult", async () => {
        const field = $("leakPassword");
        if (!window.crypto?.subtle) throw new Error("This check works only in ALFRED on this PC, not from another device.");
        const bytes = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(field.value));
        field.value = "";
        const code = [...new Uint8Array(bytes)].map(byte => byte.toString(16).padStart(2, "0")).join("").toUpperCase();
        const {endings} = await post("/api/ai/password-check/", {prefix: code.slice(0, 5)}), times = endings[code.slice(5)];
        return times ? `<div class="alert alert-danger mb-0"><strong>This password is in known leaks, ${esc(times.toLocaleString("en-IN"))} time${times === 1 ? "" : "s"}.</strong> Change it everywhere you use it, and use a different one for each site.</div>`
            : `<div class="alert alert-info mb-0">It is not in the leaks that Have I Been Pwned knows. That does not make it strong or safe.</div>`;
    });

    ask("schemeForm", "schemeResult", async () => {
        const {schemes} = await post("/api/ai/schemes/", Object.fromEntries(new FormData($("schemeForm")))), words = {may: "You may qualify", unknown: "Answer more to know", no: "Does not seem to fit"};
        return `<ul class="home-attention-list mb-0">${schemes.map(row => `<li class="d-block"><h3 class="h6 mb-1">${esc(row.name)} <span class="status-pill">${words[row.state]}</span></h3><p class="mb-1">${esc(row.gives)}</p>
            <ul class="small mb-1">${row.rules.map(rule => `<li class="d-list-item p-0 bg-transparent">${esc(rule.text)}: ${rule.ok === null ? "not answered" : rule.ok ? "yes" : "no"}</li>`).join("")}</ul>
            <p class="small mb-0">Papers: ${esc(row.papers)}. ${out(row.url, "Official rules")} (${esc(row.dated)}), read on ${esc(day(row.read))}. Rules can have changed since.</p></li>`).join("")}</ul>`;
    });

    load().catch(error => say(error.message || "Your complaints could not be opened."));
});
