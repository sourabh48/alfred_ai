// Documents > WhatsApp chats: import an exported chat, summarise it on this PC, delete it, or confirm one shared from the phone.
(function () {
    const $ = id => document.getElementById(id), URL = "/api/whatsapp-chats/", esc = v => Alfred.escapeHtml(String(v ?? ""));
    if (!$("whatsappChats")) return;
    const KINDS = { money: "Money", date: "Date or plan", task: "Request" };

    function say(text, kind) {
        $("whatsappChatsFeedback").className = text ? `alert alert-${kind} mb-2` : "d-none alert mb-2";
        $("whatsappChatsFeedback").textContent = text;
    }

    function render(data) {
        $("whatsappShared").classList.toggle("d-none", !data.shared);
        $("whatsappSharedName").textContent = data.shared;
        $("whatsappChatList").innerHTML = data.chats.map(c => `<li class="data-row" data-id="${esc(c.id)}"><div class="d-flex flex-wrap gap-2 align-items-center">
            <strong>${esc(c.title)}</strong><span class="muted small">${c.total} messages, ${esc(c.first)} to ${esc(c.last)}</span>
            <button type="button" class="btn btn-outline-primary btn-sm" data-act="summarise" aria-label="Summarise ${esc(c.title)} on this PC">Summarise on this PC</button>
            <button type="button" class="btn btn-outline-danger btn-sm" data-act="delete" aria-label="Delete chat ${esc(c.title)}">Delete</button></div><div data-slot="summary"></div></li>`).join("")
            || `<li class="small">No chats imported yet.</li>`;
        if (data.error) say(data.error, "danger");
        if (data.imported) say(`${data.imported.title}: ${data.imported.added} new message${data.imported.added === 1 ? "" : "s"} added, ${data.imported.skipped} already here.`, "success");
    }

    function post(body) {
        return Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify(body) }).then(data => { render(data); return data; });
    }

    $("whatsappChatForm").addEventListener("submit", event => {
        event.preventDefault();
        const file = $("whatsappChatFile").files[0];
        if (!file) return say("Choose the exported .txt or .zip first.", "danger");
        const form = new FormData();
        form.append("chat", file);
        Alfred.whileSending(event.currentTarget, Alfred.fetchJSON(URL, { method: "POST", body: form })).then(data => { render(data); $("whatsappChatFile").value = ""; })
            .catch(error => say(error.message, "danger"));
    });
    $("whatsappSharedImport").addEventListener("click", () => post({ action: "import_shared" }).catch(error => say(error.message, "danger")));
    $("whatsappSharedDiscard").addEventListener("click", () => post({ action: "discard_shared" }).then(() => say("Discarded.", "success")).catch(error => say(error.message, "danger")));

    $("whatsappChatList").addEventListener("click", event => {
        const button = event.target.closest("button[data-act]"), row = event.target.closest("[data-id]");
        if (!button || !row) return;
        if (button.dataset.act === "remind") return remindForm(row.dataset.id, button.closest("[data-cand]"), row.candidates[button.closest("[data-cand]").dataset.cand]);
        if (button.dataset.act === "cancel-remind") return button.closest("form").remove();
        if (button.dataset.act === "spend") return spendForm(row.dataset.id, button.closest("[data-cand]"), row.candidates[button.closest("[data-cand]").dataset.cand]);
        if (button.dataset.act === "delete") {
            if (window.confirm("Delete this imported chat from ALFRED? Your WhatsApp is not changed.")) post({ action: "delete", id: row.dataset.id }).then(() => say("Deleted.", "success")).catch(error => say(error.message, "danger"));
            return;
        }
        button.disabled = true;
        row.querySelector("[data-slot=summary]").textContent = "The local AI is reading the chat…";
        Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify({ action: "summarise", id: row.dataset.id }) }).then(data => {
            const s = data.summary;
            row.candidates = s.candidates;
            row.querySelector("[data-slot=summary]").innerHTML = `<p class="small muted mb-1">${esc(s.note)} Covers ${esc(s.covers)}.</p>
                <div class="small" style="white-space: pre-wrap">${esc(s.summary || "The local AI gave no summary.")}</div>
                ${s.candidates.length ? `<h3 class="h6 mt-2">Found in the messages</h3><ul class="small mb-0">${s.candidates.map((c, i) => `<li data-cand="${i}">${KINDS[c.kind]}, message ${c.n} from ${esc(c.sender)}: ${esc(c.text)}
                    <button type="button" class="btn btn-outline-secondary btn-sm py-0 ms-1" data-act="remind" aria-label="Add a reminder for message ${c.n}">Remind me</button>${c.kind === "money" ? `
                    <button type="button" class="btn btn-outline-secondary btn-sm py-0 ms-1" data-act="spend" aria-label="Add message ${c.n} as a spend">Add as a spend</button>` : ""}</li>`).join("")}</ul>` : ""}`;
        }).catch(error => { row.querySelector("[data-slot=summary]").textContent = error.message; }).finally(() => { button.disabled = false; });
    });

    // Nothing is saved until the person checks the words and the day and presses Save.
    function remindForm(chat, item, candidate) {
        if (item.querySelector("form")) return;
        const day = d => d.toLocaleDateString("en-CA"), today = new Date(), tomorrow = new Date(Date.now() + 864e5), id = `remind-${chat}-${item.dataset.cand}`;
        item.insertAdjacentHTML("beforeend", `<form class="d-flex flex-wrap align-items-end gap-2 mt-1 mb-2">
            <div class="flex-grow-1"><label class="form-label small mb-0" for="${id}Text">Reminder</label>
            <input class="form-control form-control-sm" id="${id}Text" maxlength="200" required value="${esc(candidate.text.slice(0, 200))}"></div>
            <div><label class="form-label small mb-0" for="${id}Due">On</label>
            <input class="form-control form-control-sm" type="date" id="${id}Due" required min="${day(today)}" value="${day(tomorrow)}"></div>
            <button class="btn btn-primary btn-sm" type="submit">Save reminder</button>
            <button class="btn btn-outline-secondary btn-sm" type="button" data-act="cancel-remind">Cancel</button></form>`);
        const form = item.querySelector("form");
        form.addEventListener("submit", event => {
            event.preventDefault();
            Alfred.whileSending(form, Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify({ action: "remind", text: $(`${id}Text`).value, due: $(`${id}Due`).value }) }))
                .then(data => { form.outerHTML = `<p class="small mb-1" role="status">${esc(data.reminder.message)}</p>`; })
                .catch(error => say(error.message, "danger"));
        });
    }

    // ASSIST2-023: money from a chat becomes a spend only when the person checks the words, amount and day and presses Save.
    function spendForm(chat, item, candidate) {
        if (item.querySelector("form")) return;
        const id = `spend-${chat}-${item.dataset.cand}`, today = new Date().toLocaleDateString("en-CA"), said = (candidate.at || "").slice(0, 10);
        item.insertAdjacentHTML("beforeend", `<form class="d-flex flex-wrap align-items-end gap-2 mt-1 mb-2">
            <div class="flex-grow-1"><label class="form-label small mb-0" for="${id}What">Spent on</label>
            <input class="form-control form-control-sm" id="${id}What" maxlength="120" required value="${esc(candidate.text.slice(0, 120))}"></div>
            <div><label class="form-label small mb-0" for="${id}Amount">Amount</label>
            <input class="form-control form-control-sm" id="${id}Amount" inputmode="decimal" required size="9" value="${esc(candidate.amount || "")}"></div>
            <div><label class="form-label small mb-0" for="${id}Day">On</label>
            <input class="form-control form-control-sm" type="date" id="${id}Day" required max="${today}" value="${esc(said && said <= today ? said : today)}"></div>
            <button class="btn btn-primary btn-sm" type="submit">Save spend</button>
            <button class="btn btn-outline-secondary btn-sm" type="button" data-act="cancel-remind">Cancel</button></form>`);
        const form = item.querySelector("form");
        form.addEventListener("submit", event => {
            event.preventDefault();
            Alfred.whileSending(form, Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify({ action: "spend", description: $(`${id}What`).value, amount: $(`${id}Amount`).value, day: $(`${id}Day`).value }) }))
                .then(data => { form.outerHTML = `<p class="small mb-1" role="status">${esc(data.spend.message)}</p>`; })
                .catch(error => say(error.message, "danger"));
        });
    }

    Alfred.fetchJSON(URL).then(render).catch(error => say(error.message, "danger"));
})();
