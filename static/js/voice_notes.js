/* Notes (3.0): speak or type, check the words, save. The recording goes only to this PC's speech-to-text (voice.js)
   and is not kept. Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/voice-notes/", speak = $("noteSpeak"), hint = $("noteVoice");
    const DETAILS = {title: "noteTitle", collection: "noteCollection", source: "noteSource", source_url: "noteSourceUrl", document: "noteDocument"};
    let data = null, editing = null, reminding = null;
    const IDLE = "Nothing is kept until you press Save.";
    const say = text => Alfred.setHTML($("notesStatus"), text ? `<div class="alert alert-info py-2 mb-0">${esc(text)}</div>` : "");  // stays in view beside the pressed button
    const when = iso => new Date(iso).toLocaleString("en-IN", {day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit"});
    const short = text => text.length > 40 ? `${text.slice(0, 40)}…` : text;
    const button = (act, id, label, about, ref = "") => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-id="${esc(id)}" data-ref="${esc(ref)}" aria-label="${esc(label)}: ${esc(short(about))}">${esc(label)}</button>`;

    function list() {
        const wanted = $("notesFind").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        const rows = data.notes.filter(row => { const all = [row.title, row.text, row.collection, row.collection && `collection:${row.collection.replace(/\s+/g, "-")}`, row.source, row.document_text, row.link?.label].join(" ").toLowerCase(); return wanted.every(word => all.includes(word)); });
        const jumps = (label, links) => links.length ? `<p class="small mb-1">${label}: ${links.map(link => link.id ? `<a href="#note-${esc(link.id)}" data-note="${esc(link.id)}">${esc(link.title)}</a>` : `${esc(link.title)} (no note with this title yet)`).join(", ")}</p>` : "";
        Alfred.setHTMLIfChanged("notesList", rows.map(row => `<li class="d-block" id="note-${esc(row.id)}" tabindex="-1">${row.title ? `<h3 class="h6 mb-1">${esc(row.title)}</h3>` : ""}<p class="mb-1" style="white-space: pre-wrap; overflow-wrap: anywhere">${esc(row.text)}</p>
            ${jumps("Links to", row.links)}${jumps("Linked from", row.backlinks)}
            <p class="small mb-1">Source: ${row.source_url ? `<a href="${esc(row.source_url)}" target="_blank" rel="noopener noreferrer">${esc(row.source)}</a>` : esc(row.source)}${row.collection ? ` · Collection: ${esc(row.collection)}` : ""}${row.document_text ? ` · Document: ${esc(row.document_text)}` : ""}</p>
            <p class="small mb-2">${esc(when(row.at))}${row.link ? ` · ${row.link.url ? `<a href="${esc(row.link.url)}">${esc(row.link.label)}</a>` : esc(row.link.label)}` : ""}</p>
            ${row.offers.length ? `<div class="d-flex flex-wrap align-items-center gap-1 mb-2"><span class="small">Is it about one of these?</span>${row.offers.map(offer => button("link", row.id, offer.label, row.text, offer.ref)).join("")}${button("unlink", row.id, "None of these", row.text)}</div>` : ""}
            <div class="d-flex flex-wrap gap-1">${button("remind", row.id, "Remind me", row.text)}${button("shopping", row.id, "Add to shopping list", row.text)}${button("to-do", row.id, "Add to to-do list", row.text)}
            ${row.link ? button("unlink", row.id, "Remove link", row.text) : ""}${button("edit", row.id, "Change", row.text)}${button("remove", row.id, "Remove", row.text)}</div></li>`).join("")
            || `<li>${wanted.length ? "Nothing matches." : "No notes yet."}</li>`);
    }

    // The topics on a ring, joined when they share notes. The list under it holds the same facts for everyone.
    function topics() {
        $("topicBox").hidden = !data.topics.length;
        const label = topic => topic.kind === "tag" ? `#${topic.name}` : topic.name, key = topic => `${topic.kind} ${topic.name}`;
        const word = topic => esc(topic.kind === "tag" ? `#${topic.name}` : `collection:${topic.name.replace(/\s+/g, "-")}`);
        Alfred.setHTMLIfChanged("topicList", data.topics.map(topic => `<li class="d-block"><button type="button" class="btn btn-sm btn-outline-primary" data-topic="${word(topic)}">${esc(label(topic))}</button>
            <span class="small">${topic.kind === "tag" ? "Tag" : "Collection"}, ${topic.count} note${topic.count === 1 ? "" : "s"}${topic.with.length ? `. Together with ${topic.with.map(other => `${esc(label(other))} (${other.count})`).join(", ")}` : ""}</span></li>`).join(""));
        const shown = data.topics.slice(0, 14), at = new Map(shown.map((topic, i) => [key(topic), [280 + 190 * Math.sin(2 * Math.PI * i / shown.length), 210 - 160 * Math.cos(2 * Math.PI * i / shown.length)]]));
        const lines = shown.flatMap(topic => topic.with.filter(other => at.has(key(other)) && key(topic) < key(other)).map(other => { const [a, b] = [at.get(key(topic)), at.get(key(other))]; return `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="currentColor" stroke-opacity=".35" stroke-width="${Math.min(1 + other.count, 6)}"/>`; }));
        Alfred.setHTML($("topicMap"), `<svg class="d-block w-100" viewBox="0 0 560 420">${lines.join("")}${shown.map(topic => { const [x, y] = at.get(key(topic)); return `<circle cx="${x}" cy="${y}" r="${Math.min(6 + topic.count * 2, 18)}" fill="var(--bs-primary)"/><text x="${x}" y="${y + 34}" text-anchor="middle" font-size="15" fill="currentColor">${esc(label(topic).slice(0, 18))}</text>`; }).join("")}</svg>`);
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
        const paper = $("noteDocument").value;
        Alfred.setHTMLIfChanged("noteDocument", `<option value="">None</option>${data.documents.map(row => `<option value="${esc(row.id)}">${esc(row.name)}</option>`).join("")}`);
        $("noteDocument").value = paper;
        Alfred.setHTMLIfChanged("noteCollections", data.collections.map(name => `<option value="${esc(name)}"></option>`).join(""));
        list();
        topics();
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
        for (const [name, id] of Object.entries(DETAILS)) $(id).value = row?.[name] ?? "";
        if (row?.source === "Your own words") $("noteSource").value = "";
        if ($("noteDocument").selectedIndex < 0) $("noteDocument").value = "";
        $("noteMore").open = !!row && Object.values(DETAILS).some(id => $(id).value);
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
        for (const [name, field] of Object.entries(DETAILS)) fields[name] = $(field).value;
        if (await send("save_note", id ? {...fields, id} : fields, "Saved.")) {
            edit(null);
            const saved = id ? data.notes.find(row => row.id === id) : data.notes[0];
            if (saved?.link) say(`Saved, and linked to ${saved.link.label}.`);
            else if (saved?.offers.length) say("Saved. Choose below what it is about.");
        }
    });
    $("noteCancel").addEventListener("click", () => edit(null));
    $("notesFind").addEventListener("input", () => { if (data) list(); });

    $("topicList").addEventListener("click", event => {
        const topic = event.target.closest("[data-topic]");
        if (topic) { $("notesFind").value = topic.dataset.topic; list(); $("notesList").scrollIntoView({block: "start"}); }
    });

    $("notesList").addEventListener("click", event => {
        const jump = event.target.closest("[data-note]");
        if (jump) {
            event.preventDefault();
            $("notesFind").value = ""; list();
            $(`note-${jump.dataset.note}`).scrollIntoView({block: "center"}); $(`note-${jump.dataset.note}`).focus({preventScroll: true});
            return;
        }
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
            if (text) $("noteText").value = [$("noteText").value.trim(), text].filter(Boolean).join(" ").slice(0, 4000);
            hint.textContent = text ? "Check the words, then press Save. Press Speak to add more." : "No speech was heard.";
        } catch (error) {
            hint.textContent = error.name === "NotAllowedError" ? "Microphone access was not allowed. You can type the note." : error instanceof DOMException ? "The microphone could not start. You can type the note." : error.message;
        } finally { speak.disabled = save.disabled = false; speak.setAttribute("aria-pressed", "false"); label.textContent = "Speak"; }
    });

    load().catch(error => say(error.message || "Your notes could not be opened."));
});
