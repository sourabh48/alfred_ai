/* Voice notes (3.0): speak or type, check the words, save. The recording goes only to this PC's speech-to-text (voice.js)
   and is not kept. Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/voice-notes/", speak = $("noteSpeak"), hint = $("noteVoice");
    let data = null, editing = null, reminding = null;
    const IDLE = "Nothing is kept until you press Save.";
    const say = text => Alfred.setHTML($("notesStatus"), text ? `<div class="alert alert-info py-2 mb-0">${esc(text)}</div>` : "");  // stays in view beside the pressed button
    const when = iso => new Date(iso).toLocaleString("en-IN", {day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit"});
    const short = text => text.length > 40 ? `${text.slice(0, 40)}…` : text;
    const button = (act, id, label, about, ref = "") => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-id="${esc(id)}" data-ref="${esc(ref)}" aria-label="${esc(label)}: ${esc(short(about))}">${esc(label)}</button>`;

    function list() {
        const wanted = $("notesFind").value.trim().toLowerCase();
        const rows = data.notes.filter(row => !wanted || `${row.text} ${row.link?.label || ""}`.toLowerCase().includes(wanted));
        Alfred.setHTMLIfChanged("notesList", rows.map(row => `<li class="d-block"><p class="mb-1">${esc(row.text)}</p>
            <p class="small mb-2">${esc(when(row.at))}${row.link ? ` · ${row.link.url ? `<a href="${esc(row.link.url)}">${esc(row.link.label)}</a>` : esc(row.link.label)}` : ""}</p>
            ${row.offers.length ? `<div class="d-flex flex-wrap align-items-center gap-1 mb-2"><span class="small">Is it about one of these?</span>${row.offers.map(offer => button("link", row.id, offer.label, row.text, offer.ref)).join("")}${button("unlink", row.id, "None of these", row.text)}</div>` : ""}
            <div class="d-flex flex-wrap gap-1">${button("remind", row.id, "Remind me", row.text)}${button("shopping", row.id, "Add to shopping list", row.text)}${button("to-do", row.id, "Add to to-do list", row.text)}
            ${row.link ? button("unlink", row.id, "Remove link", row.text) : ""}${button("edit", row.id, "Change", row.text)}${button("remove", row.id, "Remove", row.text)}</div></li>`).join("")
            || `<li>${wanted ? "Nothing matches." : "No notes yet."}</li>`);
    }

    // A link to something since removed is kept as it is until the person picks another.
    function pick(ref, label) {
        const select = $("noteLink");
        if (label && ![...select.options].some(option => option.value === ref)) select.add(new Option(label, ref));
        select.value = ref;
        if (select.selectedIndex < 0) select.value = "auto";
    }

    function render(next) {
        const first = !data, chosen = $("noteLink").value, label = $("noteLink").selectedOptions[0]?.textContent;
        data = next;
        const kinds = [...new Set(data.targets.map(row => row.kind))];
        Alfred.setHTMLIfChanged("noteLink", `<option value="auto">Let ALFRED link it</option><option value="">Nothing in particular</option>${kinds.map(kind =>
            `<optgroup label="${esc(kind)}">${data.targets.filter(row => row.kind === kind).map(row => `<option value="${esc(row.ref)}">${esc(row.label)}</option>`).join("")}</optgroup>`).join("")}`);
        pick(first ? "auto" : chosen, first ? "" : label);
        list();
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
            return false;
        }
    }

    function edit(row) {
        editing = row?.id ?? null;
        $("noteText").value = row?.text ?? "";
        pick(!row || row.offers.length ? "auto" : row.link?.ref ?? "", row?.link?.label);
        $("noteFormTitle").textContent = row ? "Change this note" : "New note";
        $("noteCancel").hidden = !row;
        hint.textContent = IDLE;
        if (row) $("noteText").focus();
    }

    // The same words as saying it to ALFRED: "add ... to my shopping list".
    async function addToList(row, name) {
        try {
            const result = await Alfred.fetchJSON("/api/ai/actions/propose/", {method: "POST", body: JSON.stringify({text: `add ${row.text} to my ${name} list`})});
            say(result.done?.message || result.detail || "This note is too long for a list. Shorten it first.");
        } catch (error) { say(error.message || "Nothing was added."); }
    }

    $("noteForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (!data) return;
        const fields = {text: $("noteText").value, link: $("noteLink").value}, id = editing;
        if (await send("save_note", id ? {...fields, id} : fields, "Saved.")) {
            edit(null);
            const saved = id ? data.notes.find(row => row.id === id) : data.notes[0];
            if (saved?.link) say(`Saved, and linked to ${saved.link.label}.`);
            else if (saved?.offers.length) say("Saved. Choose below what it is about.");
        }
    });
    $("noteCancel").addEventListener("click", () => edit(null));
    $("notesFind").addEventListener("input", () => { if (data) list(); });

    $("notesList").addEventListener("click", event => {
        const target = event.target.closest("[data-act]"), row = target && data.notes.find(item => item.id === target.dataset.id);
        if (!row) return;
        const {act} = target.dataset;
        if (act === "edit") edit(row);
        else if (act === "link" || act === "unlink") send("link_note", {id: row.id, link: target.dataset.ref}, act === "link" ? "Linked." : "Saved without a link.");
        else if (act === "shopping" || act === "to-do") addToList(row, act);
        else if (act === "remind") {
            reminding = row.id;
            for (const name of ["text", "on", "at"]) $("remindForm").elements[name].value = row.remind[name];
            $("remindBox").hidden = false;
            $(row.remind.on ? "remindText" : "remindOn").focus();
        } else if (target.dataset.sure) {
            send("remove_note", {id: row.id}, "Removed.").then(done => {
                if (done && editing === row.id) edit(null);
                if (done && reminding === row.id) $("remindBox").hidden = true;
            });
        } else { target.dataset.sure = "1"; target.textContent = "Really remove?"; target.setAttribute("aria-label", `Really remove? ${short(row.text)}`); }
    });

    $("remindForm").addEventListener("submit", async event => {
        event.preventDefault();
        const fields = Object.fromEntries(new FormData(event.target)), day = new Date(`${fields.on}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
        if (await send("remind", fields, `Reminder saved for ${day}${fields.at ? ` at ${fields.at}` : ""}.`)) $("remindBox").hidden = true;
    });
    $("remindCancel").addEventListener("click", () => { $("remindBox").hidden = true; });

    AlfredVoice.status().then(voice => {
        speak.hidden = !voice.listen || !navigator.mediaDevices?.getUserMedia;
        if (!speak.hidden) hint.textContent = `Press Speak, or type. ${IDLE}`;
    });
    speak.addEventListener("click", async () => {
        if (AlfredVoice.listening) { AlfredVoice.stop(); return; }
        const label = speak.querySelector("span"), save = $("noteSave");
        speak.setAttribute("aria-pressed", "true"); label.textContent = "Stop"; speak.disabled = save.disabled = true;
        try {
            const text = await AlfredVoice.listen(stage => {
                speak.disabled = stage !== "listening";
                hint.textContent = stage === "listening" ? "Listening. Pause or press Stop when you finish." : "Turning your speech into text on this PC.";
            });
            if (text) $("noteText").value = [$("noteText").value.trim(), text].filter(Boolean).join(" ").slice(0, 1000);
            hint.textContent = text ? "Check the words, then press Save. Press Speak to add more." : "No speech was heard.";
        } catch (error) {
            hint.textContent = error.name === "NotAllowedError" ? "Microphone access was not allowed. You can type the note." : error instanceof DOMException ? "The microphone could not start. You can type the note." : error.message;
        } finally { speak.disabled = save.disabled = false; speak.setAttribute("aria-pressed", "false"); label.textContent = "Speak"; }
    });

    load().catch(error => say(error.message || "Your notes could not be opened."));
});
