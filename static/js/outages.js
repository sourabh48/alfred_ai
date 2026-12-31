// Planned power and water cuts on the Bills page (L3-OUTAGE).
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), API = "/api/ai/outages/", e = value => Alfred.escapeHtml(String(value ?? ""));
    if (!$("outages")) return;
    const say = text => { $("outageStatus").textContent = text; }, form = $("outageForm"), links = $("outageLinkForm");
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"});
    let data = null, editing = null;

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("outageLinks", [["power", "Open the power company's notices"], ["water", "Open the water board's notices"]].filter(([kind]) => data.links[kind])
            .map(([kind, label]) => `<a class="me-3" href="${e(data.links[kind])}" target="_blank" rel="noopener noreferrer">${label}</a>`).join(""));
        if (!links.contains(document.activeElement)) for (const kind of ["power", "water"]) links.elements[kind].value = data.links[kind];
        Alfred.setHTMLIfChanged("outageRows", data.cuts.map(row => `<li><span><strong>${e(row.title)}: ${e(day(row.on))}, ${e(row.when)}</strong>${row.area || row.note ? `<br><small>${e([row.area, row.note].filter(Boolean).join(" · "))}</small>` : ""}</span>
            <span class="ms-auto d-flex gap-1"><button type="button" class="btn btn-sm btn-outline-secondary" data-cut="${e(row.id)}" data-act="edit" aria-label="Change ${e(row.title)} on ${e(day(row.on))}">Change</button>
            <button type="button" class="btn btn-sm btn-outline-secondary" data-cut="${e(row.id)}" data-act="remove" aria-label="Remove ${e(row.title)} on ${e(day(row.on))}">Remove</button></span></li>`).join("") || "<li>No planned cut saved.</li>");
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
    function edit(row) {
        editing = row?.id ?? null;
        form.reset();
        if (row) for (const field of form.elements) if (field.name) field.value = row[field.name];
        $("outageSummary").textContent = row ? "Change this cut" : "Add a cut";
        $("outageCancel").hidden = !row; $("outageBox").open = Boolean(row);
        if (row) form.elements.kind.focus();
    }
    $("outageRead").addEventListener("submit", async event => {
        event.preventDefault();
        try {
            const {fields, missing} = await Alfred.fetchJSON(`${API}read/`, {method: "POST", body: JSON.stringify({text: $("outageText").value})});
            for (const [name, value] of Object.entries(fields)) form.elements[name].value = value;
            $("outageText").value = "";
            say(missing.length ? `Filled in what the notice says clearly. Add ${missing.join(" and ")} yourself.` : "Filled in. Check it, then save.");
            form.elements.kind.focus();
        } catch (error) { say(error.message || "The notice could not be read."); }
    });
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save", {...Object.fromEntries(new FormData(form)), ...(editing ? {id: editing} : {})}, "Saved.")) edit(null);
    });
    $("outageCancel").addEventListener("click", () => edit(null));
    links.addEventListener("submit", event => { event.preventDefault(); send("links", Object.fromEntries(new FormData(links)), "Saved."); });
    $("outageRows").addEventListener("click", event => {
        const button = event.target.closest("[data-cut]"), row = button && data.cuts.find(item => item.id === button.dataset.cut);
        if (!row) return;
        if (button.dataset.act === "edit") edit(row);
        else if (confirm("Remove this cut?")) send("remove", {id: row.id}, "Removed.");
    });
    load().catch(error => say(error.message || "The planned cuts could not be loaded."));
});
