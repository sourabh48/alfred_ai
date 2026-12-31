/* Home lists (3.0): one screen for every list. The server describes each list's fields, records and words; this only draws them.
   Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/home-lists/";
    let data = null, key = "", editing = null, logging = null;
    const say = text => { $("listsStatus").textContent = text; };
    const today = () => { const now = new Date(); return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`; };
    const list = () => data.lists.find(item => item.key === key);
    const button = (act, id, label, about, extra = "") => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-id="${esc(id)}" ${extra} aria-label="${esc(label)}: ${esc(about)}">${esc(label)}</button>`;

    function input(spec, value, prefix) {
        const id = `${prefix}_${spec.name}`, common = `id="${id}" name="${spec.name}"${spec.required ? " required" : ""}`;
        const control = spec.kind === "choice"
            ? `<select class="form-select" ${common}>${spec.options.map(([code, label]) => `<option value="${esc(code)}"${code === value ? " selected" : ""}>${esc(label)}</option>`).join("")}</select>`
            : spec.kind === "long" ? `<textarea class="form-control" ${common} rows="3" maxlength="${spec.limit}">${esc(value)}</textarea>`
            : `<input class="form-control" ${common} value="${esc(value)}" ${spec.kind === "day" ? 'type="date"' : `maxlength="${spec.limit}"${["money", "number", "whole"].includes(spec.kind) ? ' inputmode="decimal"' : ""}${spec.hint ? ` placeholder="${esc(spec.hint)}"` : ""} autocomplete="off"`}>`;
        return `<div class="${spec.kind === "long" ? "col-12" : "col-md-4"}"><label class="form-label" for="${id}">${esc(spec.label)}</label>${control}</div>`;
    }

    function nav() {
        const groups = [...new Set(data.lists.map(item => item.group))];
        Alfred.setHTMLIfChanged("listsNav", groups.map(group => `<h2 class="h6 mt-2">${esc(group)}</h2><div class="d-flex flex-wrap gap-2 mb-2">${data.lists.filter(item => item.group === group).map(item => {
            const late = item.rows.some(row => row.late), soon = item.rows.some(row => row.soon);
            return `<a class="btn btn-sm ${item.key === key ? "btn-primary" : "btn-outline-secondary"}" href="#${item.key}"${item.key === key ? ' aria-current="true"' : ""}><i class="fa-solid fa-${esc(item.icon)}" aria-hidden="true"></i> ${esc(item.title)}${item.rows.length ? ` (${item.rows.length})` : ""}${late ? ", late" : soon ? ", soon" : ""}</a>`;
        }).join("")}</div>`).join(""));
    }

    function edit(row, start) {
        const spec = list(), values = row?.values || start || {};
        editing = row?.id ?? null;
        $("rowSummary").textContent = row ? `Change ${row.title}` : spec.add;
        Alfred.setHTML($("rowForm"), `${spec.fields.map(item => input(item, values[item.name] ?? item.start, "row")).join("")}
            <div class="col-12 d-flex gap-2"><button type="submit" class="btn btn-primary">Save</button>${row ? '<button type="button" class="btn btn-outline-secondary" data-act="cancel">Cancel</button>' : ""}</div>`);
        $("rowBox").open = Boolean(row || start);
        if (row || start) $("rowForm").elements[0].focus();
    }

    function record(row, kind) {
        const log = list().logs.find(item => item.kind === kind);
        logging = {id: row.id, kind};
        Alfred.setHTML($("logForm"), `<p class="col-12 mb-0"><strong>${esc(row.title)}</strong>: ${esc(log.label)}</p>${log.fields.map(item => input(item, item.from ? row.values[item.from] : item.kind === "day" ? today() : item.start, "log")).join("")}
            <div class="col-12 d-flex gap-2"><button type="submit" class="btn btn-primary">Save</button><button type="button" class="btn btn-outline-secondary" data-act="cancel-log">Cancel</button></div>`);
        $("logForm").hidden = false;
        $("logForm").scrollIntoView({block: "nearest"}); $("logForm").elements[0].focus();
    }

    function draw() {
        nav();
        const spec = list();
        $("listCard").hidden = !spec;
        if (!spec) return;
        $("listTitle").textContent = spec.title;
        Alfred.setHTMLIfChanged("listCopy", `${esc(spec.copy)} ${spec.links.map(link => `<a href="${esc(link.url)}" target="_blank" rel="noopener noreferrer">${esc(link.label)}</a>`).join(" ")}`);
        Alfred.setHTMLIfChanged("listTotals", spec.totals.map(line => `<li>${esc(line)}</li>`).join(""));
        Alfred.setHTMLIfChanged("listRows", spec.rows.map(row => `<li class="flex-wrap"><span><strong>${esc(row.title)}</strong>${row.late ? ' <span class="status-pill status-high">Late</span>' : row.soon ? ' <span class="status-pill status-guarded">Soon</span>' : ""}
            <br><small>${row.lines.map(esc).join(" · ")}${row.values.note ? ` · ${esc(row.values.note)}` : ""}</small>${row.values.items || row.values.ideas ? `<br><small style="white-space: pre-line">${esc(row.values.items || row.values.ideas)}</small>` : ""}
            ${row.log.length ? `<details class="mt-1"><summary><small>Record (${row.log.length + row.older})</small></summary><ul class="list-unstyled mb-0">${row.log.map(entry => `<li class="d-flex gap-2 align-items-center py-1"><small>${esc(entry.kind)}: ${esc(entry.text)}</small>${button("unlog", row.id, "Take back", `${entry.kind} ${entry.text}`, `data-entry="${esc(entry.id)}"`)}</li>`).join("")}${row.older ? `<li><small>${row.older} older ones are kept but not shown.</small></li>` : ""}</ul></details>` : ""}</span>
            <span class="ms-auto d-flex flex-wrap gap-1">${spec.logs.map(log => button("log", row.id, log.label, row.title, `data-kind="${log.kind}"`)).join("")}${row.pay ? button("pay", row.id, "Pay by UPI", row.title) : ""}${row.copy ? button("copy", row.id, "Copy listing", row.title) : ""}
            ${row.print ? `<a class="btn btn-sm btn-outline-secondary" href="/household/print/${spec.key}/?id=${encodeURIComponent(row.id)}" target="_blank" rel="noopener">${esc(row.print)}</a>` : ""}${button("edit", row.id, "Change", row.title)}${button("remove", row.id, "Remove", row.title)}</span></li>`).join("") || "<li>Nothing here yet.</li>");
        drawFamily(spec);
        Alfred.setHTMLIfChanged("listSuggest", spec.suggestions.length ? `<h3 class="h6">In your records, not in this list</h3><ul class="home-attention-list">${spec.suggestions.map(name => `<li><span>${esc(name)}</span><span class="ms-auto">${button("suggest", name, "Check and add", name)}</span></li>`).join("")}</ul>` : "");
    }

    function drawFamily(spec) {
        Alfred.setHTMLIfChanged("listFamily", spec.family.map(from => `<h3 class="h6">From ${esc(from.who)}</h3><ul class="home-attention-list">${from.rows.map(row => `<li><span><strong>${esc(row.title)}</strong>${row.late ? ' <span class="status-pill status-high">Late</span>' : row.soon ? ' <span class="status-pill status-guarded">Soon</span>' : ""}<br><small>${row.lines.map(esc).join(" · ")}</small></span></li>`).join("")}</ul>`).join("")
            + (data.unread.length ? `<p class="small">The lists of ${data.unread.map(esc).join(", ")} could not be read just now.</p>` : ""));
        $("listShare").hidden = !data.linked && !spec.shared; $("listShareOn").checked = spec.shared;
    }
    $("listShareOn").addEventListener("change", async event => {
        const on = event.target.checked;
        if (!await send("share", {on}, on ? "Your family can read this list now." : "Only you see this list now.")) event.target.checked = list().shared;
    });

    function choose(focus) {
        const wanted = location.hash.slice(1);
        key = data.lists.some(item => item.key === wanted) ? wanted : key || data.lists.find(item => item.rows.some(row => row.late || row.soon))?.key || data.lists[0].key;
        $("logForm").hidden = true; $("listExtra").hidden = true;
        draw(); edit(null);
        if (focus) $("listTitle").focus();
    }

    const load = async () => { data = await Alfred.fetchJSON(API); choose(false); say(""); };

    async function send(action, fields, done) {
        try {
            data = await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields: {list: key, ...fields}, revision: data.revision})});
            $("listExtra").hidden = true;  // a payment code drawn before this change may ask for the wrong amount
            draw(); say(done);
            return true;
        } catch (error) {
            if (error.status === 409) { data = await Alfred.fetchJSON(API).catch(() => data); draw(); }
            say(error.message || "Nothing was changed."); $("listsStatus").scrollIntoView({block: "center"});
            return false;
        }
    }

    const values = form => Object.fromEntries(new FormData(form));
    $("rowForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save", {values: values(event.target), ...(editing ? {id: editing} : {})}, "Saved.")) edit(null);
    });
    $("logForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("log", {...logging, values: values(event.target)}, "Saved.")) $("logForm").hidden = true;
    });

    document.addEventListener("click", async event => {
        const target = event.target.closest("[data-act]");
        if (!target || !data) return;
        const {act, id} = target.dataset, spec = list(), row = spec.rows.find(item => item.id === id);
        if (act === "cancel") edit(null);
        else if (act === "cancel-log") $("logForm").hidden = true;
        else if (act === "suggest") edit(null, {name: id});
        else if (!row) return;
        else if (act === "edit") edit(row);
        else if (act === "log") {
            const log = spec.logs.find(item => item.kind === target.dataset.kind);
            if (log.quick && !row.log.some(entry => entry.kind === log.label && entry.day === today())) send("log", {id, kind: log.kind, values: Object.fromEntries(log.fields.map(item => [item.name, item.kind === "day" ? today() : ""]))}, `${row.title}: noted for today.`);
            else record(row, log.kind);
        } else if (act === "unlog") send("unlog", {id, entry: target.dataset.entry}, "Taken back.");
        else if (act === "copy") { await navigator.clipboard.writeText(row.copy).then(() => say("Copied. Paste it where you sell."), () => { $("listExtra").textContent = row.copy; $("listExtra").hidden = false; }); }
        else if (act === "pay") {
            const box = $("listExtra");
            try {
                const pay = await Alfred.fetchJSON(`${API}${key}/${encodeURIComponent(id)}/code/`);
                Alfred.setHTML(box, `<p class="mb-2">Scan with any UPI app to pay <strong>${esc(pay.amount)}</strong> to <strong>${esc(pay.upi)}</strong>. Your app shows the name; check it before you approve. Then record it here.</p>
                    <div style="width: 12rem">${pay.svg}</div><a class="btn btn-sm btn-outline-primary mt-2" href="${esc(pay.link)}">Open in a UPI app on this device</a>`);
            } catch (error) { box.textContent = error.message || "The code could not be made."; }
            box.hidden = false; box.scrollIntoView({block: "nearest"});
        } else if (target.dataset.sure) send("remove", {id}, "Removed.");
        else { target.dataset.sure = "1"; target.textContent = "Really remove?"; target.setAttribute("aria-label", `Really remove ${row.title}?`); }
    });

    window.addEventListener("hashchange", () => { if (data) choose(true); });
    load().catch(error => say(error.message || "Your lists could not be opened."));
    window.addEventListener("pageshow", event => { if (event.persisted) load().catch(error => say(error.message)); });  // Back shows the kept page: read the list again
});
