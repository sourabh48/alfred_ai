// Settings > Mailbox (ASSIST2-019/020) and Google Contacts and Drive (ASSIST2-021). Every list is rendered as text.
(function () {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const NAMES = { google: "Gmail", microsoft: "Outlook" }, BUCKETS = { needs_reply: "Needs a reply", bills: "Bills", newsletters: "Newsletters", other: "Other" };
    const ACTIONS = { label: "Add label", archive: "Archive", read: "Mark read", unread: "Mark unread", star: "Star", trash: "Move to Trash" };
    const options = Object.entries(ACTIONS).map(([v, t]) => `<option value="${v}">${t}</option>`).join("");

    function say(box, text, kind) {
        $(box).className = text ? `alert alert-${kind} mb-2` : "d-none alert mb-2";
        $(box).textContent = text;
    }

    if ($("settingsMailbox")) {
        const URL = "/api/settings/mailbox/";
        let state = null;
        const post = (body, done) => Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify(body) })
            .then(data => { say("mailboxFeedback", done || "", "success"); render(data); return data; })
            .catch(error => { say("mailboxFeedback", error.message, "danger"); throw error; });

        function change(item) {
            return `${esc(ACTIONS[item.action])}${item.label ? ` "${esc(item.label)}"` : ""}: ${esc(item.subject || "(no subject)")} <span class="muted">from ${esc(item.from)}${item.rule ? `, rule ${esc(item.rule)}` : ""}</span>`;
        }

        function card(provider, box) {
            const id = `mailbox-${provider}`, name = NAMES[provider];
            if (!box.available) return `<div class="data-row" id="${id}"><h3 class="h6 mb-1">${name}</h3><p class="small mb-0">${provider === "google" ? "Google" : "Microsoft"} sign-in is not set up yet. Add its client id and secret under Online services first.</p></div>`;
            if (!box.connected) return `<div class="data-row" id="${id}"><h3 class="h6 mb-1">${name}</h3><p class="small mb-2">Not connected.</p>
                <a class="btn btn-outline-primary btn-sm" href="#settingsConnectedAccounts">Connect ${name} (read-only)</a></div>`;
            const rules = box.rules.map(r => `<li class="d-flex flex-wrap gap-2 align-items-center mb-1"><span>${esc(r.name)}: ${r.field === "from" ? "from" : "subject"} contains "${esc(r.contains)}", ${esc(ACTIONS[r.action])}${r.label ? ` "${esc(r.label)}"` : ""}${r.on ? "" : " (paused)"}</span>
                <button type="button" class="btn btn-outline-secondary btn-sm py-0" data-act="${r.on ? "pause_rule" : "resume_rule"}" data-id="${esc(r.id)}" aria-label="${r.on ? "Pause" : "Resume"} rule ${esc(r.name)}">${r.on ? "Pause" : "Resume"}</button>
                <button type="button" class="btn btn-outline-danger btn-sm py-0" data-act="delete_rule" data-id="${esc(r.id)}" aria-label="Delete rule ${esc(r.name)}">Delete</button></li>`).join("");
            const pending = box.pending.length ? `<form data-form="apply"><fieldset><legend class="h6">Waiting for your approval (${box.pending.length})</legend>
                ${box.pending.map((p, i) => `<div class="form-check"><input class="form-check-input" type="checkbox" id="${id}-p${i}" value="${i}" checked><label class="form-check-label small" for="${id}-p${i}">${change(p)}</label></div>`).join("")}
                <button class="btn btn-primary btn-sm mt-2" type="submit">Apply ticked changes</button></fieldset></form>` : "";
            const last = box.log.find(b => b.kind === "batch" && !b.undone);
            const log = box.log.length ? `<details class="small mt-2"><summary>Change log</summary><ul class="mb-0">${box.log.map(b => `<li>${esc(new Date(b.at).toLocaleString())}: ${b.kind === "undo" ? "undone" : "applied"} ${b.changes.length} change${b.changes.length === 1 ? "" : "s"}${b.undone && b.kind === "batch" ? " (later undone)" : ""}
                <ul>${b.changes.map(c => `<li>${change(c)}: ${esc(c.result)}</li>`).join("")}</ul></li>`).join("")}</ul></details>` : "";
            const organize = box.organize ? `<h4 class="h6 mt-3">Your rules</h4><ul class="list-unstyled small mb-2">${rules || "<li>No rules yet.</li>"}</ul>
                <form class="d-flex flex-wrap gap-2 align-items-end" data-form="rule">
                    <div><label class="form-label small mb-1" for="${id}-rname">Rule name</label><input class="form-control form-control-sm" id="${id}-rname" maxlength="60" required></div>
                    <div><label class="form-label small mb-1" for="${id}-rfield">When</label><select class="form-select form-select-sm" id="${id}-rfield"><option value="from">From contains</option><option value="subject">Subject contains</option></select></div>
                    <div><label class="form-label small mb-1" for="${id}-rwords">Words</label><input class="form-control form-control-sm" id="${id}-rwords" maxlength="100" required></div>
                    <div><label class="form-label small mb-1" for="${id}-raction">Then</label><select class="form-select form-select-sm" id="${id}-raction">${options}</select></div>
                    <div><label class="form-label small mb-1" for="${id}-rlabel">Label (for Add label)</label><input class="form-control form-control-sm" id="${id}-rlabel" maxlength="40"></div>
                    <button class="btn btn-outline-primary btn-sm" type="submit">Add rule</button></form>
                <div class="d-flex flex-wrap gap-2 mt-2"><button type="button" class="btn btn-outline-primary btn-sm" data-act="run_rules">Check my rules against the inbox</button>
                ${last ? `<button type="button" class="btn btn-outline-secondary btn-sm" data-act="undo">Undo the last batch</button>` : ""}</div>${pending}${log}`
                : `<a class="btn btn-outline-primary btn-sm mt-2" href="/auth/${provider}/start/?purpose=organize">Turn on organizing</a>`;
            return `<div class="data-row d-block" id="${id}" data-provider="${provider}"><h3 class="h6 mb-1">${name}: ${esc(box.account)}</h3>
                <p class="small mb-2">${box.organize ? "Organizing is on." : "Read-only."}</p>
                <div class="d-flex flex-wrap gap-2"><button type="button" class="btn btn-outline-primary btn-sm" data-act="inbox">Show inbox summary</button>
                ${provider === "microsoft" ? `<button type="button" class="btn btn-outline-primary btn-sm" data-act="calendar">Show my calendar</button>` : ""}
                <button type="button" class="btn btn-outline-danger btn-sm" data-act="disconnect">Disconnect</button></div>
                <div data-slot="view" class="mt-2"></div>${organize}</div>`;
        }

        function render(data) {
            state = data;
            $("mailboxBoxes").innerHTML = Object.keys(NAMES).map(p => card(p, data.boxes[p])).join("");
            $("mailboxBoxes").setAttribute("aria-busy", "false");
            if (data.error) say("mailboxFeedback", data.error, "danger");
        }

        function showInbox(row, provider, inbox) {
            const s = inbox.summary, organize = state.boxes[provider].organize;
            row.querySelector("[data-slot=view]").innerHTML = `<p class="small mb-1">${s.total} recent messages, ${s.unread} unread. ${Object.entries(BUCKETS).map(([k, t]) => `${t}: ${s.buckets[k]}`).join(", ")}.
                ${s.top_senders.length ? `Most from ${s.top_senders.map(t => `${esc(t.who)} (${t.count})`).join(", ")}.` : ""}</p>
                <form data-form="pick"><ul class="list-unstyled small mb-2">${inbox.messages.map((m, i) => `<li>${organize ? `<input class="form-check-input me-1" type="checkbox" id="${provider}-m${i}" value="${esc(m.id)}">` : ""}<label${organize ? ` for="${provider}-m${i}"` : ""}>
                    <span class="badge text-bg-light border">${BUCKETS[m.bucket]}</span> ${m.unread ? "<strong>" : ""}${esc(m.subject || "(no subject)")}${m.unread ? "</strong>" : ""} <span class="muted">from ${esc(m.name || m.from)}</span></label> <button type="button" class="btn btn-outline-secondary btn-sm py-0" data-draft="${esc(m.id)}" aria-label="Draft a reply to ${esc(m.name || m.from)}: ${esc(m.subject)}">Draft a reply</button></li>`).join("") || "<li>No messages in the last 14 days.</li>"}</ul>
                ${organize && inbox.messages.length ? `<div class="d-flex flex-wrap gap-2 align-items-end"><div><label class="form-label small mb-1" for="${provider}-pick-action">For the ticked messages</label>
                    <select class="form-select form-select-sm" id="${provider}-pick-action">${options}</select></div>
                    <div><label class="form-label small mb-1" for="${provider}-pick-label">Label (for Add label)</label><input class="form-control form-control-sm" id="${provider}-pick-label" maxlength="40"></div>
                    <button class="btn btn-outline-primary btn-sm" type="submit">Propose these changes</button></div>` : ""}</form>`;
        }

        $("mailboxBoxes").addEventListener("click", event => {
            const button = event.target.closest("button[data-act]"), row = event.target.closest("[data-provider]");
            if (!button || !row) return;
            const provider = row.dataset.provider, act = button.dataset.act;
            if (act === "disconnect" && !window.confirm(`Disconnect ${NAMES[provider]}? Your rules and log are removed from this PC.`)) return;
            if (act === "undo" && !window.confirm("Undo every change in the last batch?")) return;
            button.disabled = true;
            post({ action: act, provider, id: button.dataset.id }, { disconnect: provider === "microsoft" ? "Disconnected. Also remove ALFRED at account.live.com/consent/Manage to end Microsoft's access." : "Disconnected; Google's access is revoked.",
                undo: "The last batch is undone.", run_rules: "Your rules were checked. Tick what to apply." }[act])
                .then(data => {
                    const fresh = $("mailboxBoxes").querySelector(`[data-provider=${provider}]`);
                    if (data.inbox && fresh) showInbox(fresh, provider, data.inbox);
                    if (data.calendar && fresh) fresh.querySelector("[data-slot=view]").innerHTML = `<ul class="small mb-0">${data.calendar.map(e => `<li>${esc(e.all_day ? e.start.slice(0, 10) : e.start.replace("T", " "))}: ${esc(e.subject)}${e.location ? `, ${esc(e.location)}` : ""}</li>`).join("") || "<li>Nothing in the next 14 days.</li>"}</ul>`;
                }).catch(() => {}).finally(() => { button.disabled = false; });
        });

        // A reply this PC's own model writes for one message. It is shown to edit and copy; ALFRED keeps and sends nothing.
        $("mailboxBoxes").addEventListener("click", event => {
            const button = event.target.closest("[data-draft]");
            if (button) {
                document.getElementById("mailDraft")?.remove();
                button.closest("li").insertAdjacentHTML("beforeend", `<div class="border rounded p-2 mt-1" id="mailDraft" data-id="${esc(button.dataset.draft)}">
                    <label class="form-label small mb-1" for="mailWish">What do you want to say? (optional)</label><input class="form-control form-control-sm mb-2" id="mailWish" maxlength="500" placeholder="Yes to Friday, but after 6 pm">
                    <button type="button" class="btn btn-primary btn-sm" data-write>Write the draft on this PC</button> <span role="status" data-draft-status></span>
                    <div data-draft-out hidden><label class="form-label small mt-2 mb-1" for="mailDraftText">Draft: check every word before you send it from your mail</label><textarea class="form-control form-control-sm" id="mailDraftText" rows="7"></textarea>
                    <button type="button" class="btn btn-outline-primary btn-sm mt-2" data-copy>Copy</button></div></div>`);
                $("mailWish").focus();
                return;
            }
            const box = event.target.closest("#mailDraft"), status = box?.querySelector("[data-draft-status]");
            if (event.target.closest("[data-copy]")) navigator.clipboard.writeText($("mailDraftText").value).then(() => { status.textContent = "Copied."; }, () => { $("mailDraftText").select(); });
            else if (event.target.closest("[data-write]")) {
                event.target.disabled = true; status.textContent = "Writing…";
                Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify({ action: "draft", provider: box.closest("[data-provider]").dataset.provider, id: box.dataset.id, wish: $("mailWish").value }) })
                    .then(({ draft }) => { $("mailDraftText").value = draft.text; box.querySelector("[data-draft-out]").hidden = false; status.textContent = `For ${draft.to}, "${draft.subject}"`; })
                    .catch(error => { status.textContent = error.message; }).finally(() => { event.target.disabled = false; });
            }
        });

        $("mailboxBoxes").addEventListener("submit", event => {
            event.preventDefault();
            const form = event.target, row = form.closest("[data-provider]"), provider = row.dataset.provider, id = `mailbox-${provider}`;
            if (form.dataset.form === "rule") post({ action: "add_rule", provider, rule: { name: $(`${id}-rname`).value, field: $(`${id}-rfield`).value,
                contains: $(`${id}-rwords`).value, action: $(`${id}-raction`).value, label: $(`${id}-rlabel`).value } }, "Rule added. It changes nothing until you approve a batch.").catch(() => {});
            if (form.dataset.form === "apply") post({ action: "apply", provider, ticked: [...form.querySelectorAll("input:checked")].map(i => Number(i.value)) }, "Done. Undo the last batch if it was wrong.").catch(() => {});
            if (form.dataset.form === "pick") post({ action: "propose", provider, ids: [...form.querySelectorAll("input:checked")].map(i => i.value),
                change: $(`${provider}-pick-action`).value, label: $(`${provider}-pick-label`).value }, "Proposed. Tick what to apply.").catch(() => {});
        });

        Alfred.fetchJSON(URL).then(render).catch(error => say("mailboxFeedback", error.message, "danger"));
    }

    if ($("settingsLibrary")) {
        const URL = "/api/settings/library/";
        function render(data) {
            $("libraryConnect").classList.toggle("d-none", !data.available || data.connected);
            $("libraryDisconnect").classList.toggle("d-none", !data.connected);
            $("libraryContactsForm").classList.toggle("d-none", !data.contacts);
            $("libraryStatus").textContent = !data.available ? "Google sign-in is not set up yet. Add its client id and secret under Online services first."
                : !data.connected ? "Not connected." : `Connected to ${data.account}: ${[data.contacts && "Contacts", data.drive && "Drive (import on the Documents page)"].filter(Boolean).join(" and ")}.`;
            if (data.error) say("libraryFeedback", data.error, "danger");
        }
        $("libraryContactsForm").addEventListener("submit", event => {
            event.preventDefault();
            Alfred.fetchJSON(`${URL}?contacts=${encodeURIComponent($("libraryContactsSearch").value)}`)
                .then(data => { say("libraryFeedback", "", ""); $("libraryContacts").innerHTML = data.contacts.map(c => `<li>${esc(c.name || c.email)}${c.email ? `, ${esc(c.email)}` : ""}${c.phone ? `, ${esc(c.phone)}` : ""}${c.organization ? ` <span class="muted">(${esc(c.organization)})</span>` : ""}</li>`).join("") || "<li>No contacts match.</li>"; })
                .catch(error => say("libraryFeedback", error.message, "danger"));
        });
        $("libraryDisconnect").addEventListener("click", event => {
            if (!window.confirm("Disconnect Google Contacts and Drive? Google's access is revoked.")) return;
            Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify({ action: "disconnect" }) })
                .then(data => { render(data); $("libraryContacts").innerHTML = ""; say("libraryFeedback", "Disconnected; Google's access is revoked.", "success"); })
                .catch(error => say("libraryFeedback", error.message, "danger"));
        });
        Alfred.fetchJSON(URL).then(render).catch(error => say("libraryFeedback", error.message, "danger"));
    }
})();
