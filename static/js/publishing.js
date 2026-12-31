/* Publishing desk (3.0): plan, draft, check quotes, copy. Nothing here posts anywhere. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/publishing/", FIELDS = {title: "articleTitle", stage: "articleStage", issue: "articleIssue", due: "articleDue", body: "articleBody"};
    let data = null, editing = null;
    const say = text => Alfred.setHTML($("deskStatus"), text ? `<div class="alert alert-info py-2 mb-0">${esc(text)}</div>` : "");
    const day = value => new Date(`${value}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const button = (act, row, label) => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-id="${esc(row.id)}" aria-label="${esc(label)}: ${esc(row.title)}">${esc(label)}</button>`;

    const quotes = row => row.quotes.length ? `<details class="mb-2" ${row.quotes.some(quote => !quote.ok) ? "open" : ""}><summary>Source check: ${row.quotes.filter(quote => quote.ok).length} of ${row.quotes.length} quotes have a source</summary>
        <div class="small mt-1">${row.quotes.map(quote => `<p class="mb-1">“${esc(quote.quote.slice(0, 160))}”: ${quote.ok ? `${quote.url ? `<a href="${esc(quote.url)}" target="_blank" rel="noopener noreferrer">${esc(quote.source)}</a>` : esc(quote.source)}, in your note ${esc(quote.note)}` : `<strong>${esc(quote.why)}</strong>`}</p>`).join("")}</div></details>` : "";
    const article = row => `<li class="d-block"><h4 class="h6 mb-1">${esc(row.title)}</h4>
        <p class="small mb-2">${esc(row.stage_text)}${row.due ? ` · ${esc(day(row.due))}${row.late ? ", overdue" : ""}` : ""}${row.issue ? ` · ${esc(row.issue)}` : ""}${row.label ? ` · <strong>${esc(row.label)}</strong>` : ""}</p>${quotes(row)}
        <div class="d-flex flex-wrap gap-1">${button("edit", row, "Open")}${row.notes.length ? button("lay_out", row, "Add the notes to the draft") + button("write_draft", row, "Let ALFRED write a draft") : ""}${row.body ? button("copy", row, "Copy text") + button("download", row, "Download text") : ""}${button("remove", row, "Remove")}</div></li>`;

    function plan() {
        const by = $("planBy").value, groups = new Map();
        for (const row of data.articles) {
            const name = by === "issue" ? row.issue || "No issue chosen" : row.due ? new Date(`${row.due}T00:00`).toLocaleDateString("en-IN", {month: "long", year: "numeric"}) : "No date yet";
            groups.set(name, [...(groups.get(name) || []), row]);
        }
        Alfred.setHTML($("planList"), [...groups].map(([name, rows]) => `<h3 class="h6 mt-3">${esc(name)}</h3><ul class="home-attention-list mb-0">${rows.map(article).join("")}</ul>`).join("") || "<p class=\"mb-0\">Nothing planned yet.</p>");
    }

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("articleIssues", data.issues.map(name => `<option value="${esc(name)}"></option>`).join(""));
        plan();
    }

    function edit(row) {
        editing = row?.id ?? null;
        for (const [name, id] of Object.entries(FIELDS)) $(id).value = row?.[name] ?? (name === "stage" ? "idea" : "");
        Alfred.setHTML($("articleNotes"), data.notes.map((note, i) => `<div class="form-check"><input class="form-check-input" type="checkbox" id="articleNote${i}" value="${esc(note.id)}" ${row?.notes.includes(note.id) ? "checked" : ""}><label class="form-check-label" for="articleNote${i}">${esc(note.name)} <span class="small">(${esc(note.source)})</span></label></div>`).join("") || "<p class=\"small mb-0\">You have no notes yet.</p>");
        $("articleFormTitle").textContent = row ? "Change this article" : "Plan an article";
    }

    const load = async () => { render(await Alfred.fetchJSON(API)); };
    async function send(action, fields, done) {
        try { render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})})); say(done); return true; }
        catch (error) { if (error.status === 409) await load().catch(() => {}); say(error.message || "Nothing was changed."); return false; }
    }

    async function hand(row, how) {
        try {
            const result = await Alfred.fetchJSON(`${API}?text=${encodeURIComponent(row.id)}`);
            if (how === "copy") { await navigator.clipboard.writeText(result.text); say("Copied. Post it yourself when you are ready."); return; }
            const link = Object.assign(document.createElement("a"), {href: URL.createObjectURL(new Blob([result.text], {type: "text/plain"})), download: result.name});
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 10000);
            say("Downloaded.");
        } catch (error) { say(error.message || "It could not be copied."); }
    }

    $("articleForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (!data) return;
        const fields = Object.fromEntries(Object.entries(FIELDS).map(([name, id]) => [name, $(id).value]));
        fields.notes = [...$("articleNotes").querySelectorAll("input:checked")].map(box => box.value);
        if (await send("save", editing ? {...fields, id: editing} : fields, "Saved.")) { edit(null); $("articleBox").open = false; }
    });
    $("articleCancel").addEventListener("click", () => { edit(null); $("articleBox").open = false; });
    $("planBy").addEventListener("change", () => { if (data) plan(); });
    $("planList").addEventListener("click", async event => {
        const target = event.target.closest("[data-act]"), row = target && data.articles.find(item => item.id === target.dataset.id);
        if (!row) return;
        const {act} = target.dataset;
        if (act === "edit") { edit(row); $("articleBox").open = true; $("articleTitle").focus(); }
        else if (act === "copy" || act === "download") hand(row, act);
        else if (act === "remove" && !target.dataset.sure) { target.dataset.sure = "1"; target.textContent = "Really remove?"; target.setAttribute("aria-label", `Really remove? ${row.title}`); }
        else {
            if (act === "write_draft") { target.disabled = true; say("Writing on this PC. This can take a minute."); }
            await send(act, {id: row.id}, act === "remove" ? "Removed." : "Added to the draft. Press Open to read it.");
            target.disabled = false;
            if (editing === row.id) { edit(null); $("articleBox").open = false; }
        }
    });

    load().then(() => edit(null)).catch(error => say(error.message || "Your plan could not be opened."));
});
