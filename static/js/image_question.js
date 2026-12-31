// ASSIST2-011: ask the local vision model about a photo from the message box; the raw image goes only to this PC's ALFRED, nothing is saved.
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), strip = $("imageQuestion"), form = $("intelligenceForm");
    if (!strip || !form) return;
    const file = $("imageQuestionFile"), status = $("imageQuestionStatus"), query = $("intelligenceQuery"), answers = $("intelligenceAnswers");
    const receipt = $("imageReceiptCard"), send = form.querySelector('button[type="submit"]');
    const screen = $("screenQuestionAttach");
    let photo = null, turn = 0, busy = false, shared = false, answered = false;
    const UNREAD = "The photo could not be read. Nothing was sent anywhere else.";

    function drop() { photo = null; shared = false; turn++; file.value = ""; strip.hidden = true; status.textContent = ""; }
    $("imageQuestionAttach").addEventListener("click", () => file.click());
    $("imageQuestionRemove").addEventListener("click", () => { drop(); query.focus(); });
    $("intelligenceNew").addEventListener("click", drop);
    window.addEventListener("pagehide", drop);
    file.addEventListener("change", () => {
        if (!file.files[0]) return;
        attach(file.files[0]);
        const large = photo.size > 8 * 1024 * 1024;
        if (large) photo = null;
        receipt.disabled = large;
        status.textContent = large ? "Photos are limited to 8 MB. Choose a smaller one."
            : "Type your question and press Ask ALFRED. The photo stays on this PC and is not saved.";
        query.focus();
    });

    function attach(picture) {
        photo = picture; shared = answered = false; turn++; strip.hidden = false;
        $("imageQuestionName").textContent = picture.name;
    }

    // ASSIST2-033: one picture of the screen or window the person picks in the browser's own dialog, then sharing stops.
    async function lookAtScreen() {
        let stream;
        try { stream = await navigator.mediaDevices.getDisplayMedia({video: true, audio: false}); }
        catch { $("intelligenceFeedback").textContent = "Your screen was not shared. Nothing was read."; return false; }
        try {
            const video = document.createElement("video");
            video.muted = true; video.srcObject = stream;
            // A window that never paints would leave this waiting with the sharing still on.
            await Promise.race([video.play(), new Promise((_, stop) => setTimeout(() => stop(new Error()), 10000))]);
            await new Promise(done => setTimeout(done, 300));  // the first frame can still show the sharing dialog
            const scale = Math.min(1, 1920 / video.videoWidth), canvas = document.createElement("canvas");
            canvas.width = Math.round(video.videoWidth * scale); canvas.height = Math.round(video.videoHeight * scale);
            canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
            const picture = await new Promise(done => canvas.toBlob(done, "image/jpeg", 0.92));
            if (!picture) throw new Error();
            attach(new File([picture], "Your screen", {type: "image/jpeg"}));
            shared = true; receipt.disabled = false;
            status.textContent = "One picture was taken and sharing has stopped. It stays on this PC and is not saved. Type your question and press Ask ALFRED.";
            return true;
        } catch { $("intelligenceFeedback").textContent = "The screen could not be read. Nothing was sent anywhere."; return false; }
        finally { stream.getTracks().forEach(track => track.stop()); }
    }
    if (navigator.mediaDevices?.getDisplayMedia) {
        screen.hidden = false;
        screen.addEventListener("click", async () => { if (!busy && await lookAtScreen()) query.focus(); });
    }

    async function read(url, headers, stage, done) {
        const ticket = turn, chosen = photo;
        busy = true; send.disabled = receipt.disabled = true; status.textContent = stage;
        try {
            const result = await Alfred.fetchJSON(url, {method: "POST", body: chosen, headers: {"Content-Type": chosen.type || "application/octet-stream", ...headers}});
            if (ticket === turn) done(result, chosen);
        } catch (error) { if (ticket === turn) status.textContent = error.message || UNREAD; }
        finally { busy = false; send.disabled = receipt.disabled = false; }
    }

    // While a photo is attached, the question is about the photo, so it never reaches the ordinary chat or the web.
    form.addEventListener("submit", event => {
        // Asked again after an answer, the screen is picked and pictured again: the old picture may no longer be true.
        const wanted = (strip.hidden || shared && answered) && !screen.hidden && !busy && /\b(?:look at|read|see|check|what(?:'s| is) on)\s+(?:my|the|this)\s+screen\b/i.test(query.value);
        if (strip.hidden && !wanted) return;
        event.preventDefault(); event.stopImmediatePropagation();
        if (wanted) { lookAtScreen().then(taken => { if (taken) form.requestSubmit(); }); return; }
        const question = query.value.trim();
        if (busy || query.readOnly || !photo || !question) return;
        if (question.length > 500) { status.textContent = "Keep a question about a photo under 500 characters."; return; }
        read("/api/ai/image-question/", {"X-Alfred-Question": encodeURIComponent(question), ...(shared ? {"X-Alfred-Picture": "screen"} : {})}, shared ? "The local AI is reading your screen…" : "The local AI is reading the photo…", (result, chosen) => {
            const row = document.createElement("article"), asked = document.createElement("div"), reply = document.createElement("div");
            const line = (tag, className, text) => Object.assign(document.createElement(tag), {className, textContent: text});
            row.dataset.photoAnswer = "";
            asked.className = "conversation-message conversation-message--user"; reply.className = "conversation-message mt-3";
            asked.append(line("span", "conversation-label", `You · photo: ${chosen.name}`), line("p", "", question));
            reply.append(line("span", "conversation-label", `ALFRED · ${result.local_model}`), line("p", "", result.answer), line("p", "small", result.note));
            row.append(asked, reply); answers.append(row); $("intelligenceEmpty").hidden = true;
            query.value = ""; answered = true; status.textContent = "Answer ready. Ask something else about this photo, or remove it.";
            row.scrollIntoView({block: "nearest"});
        });
    }, true);

    // APP2-003: the same photo becomes a spend card in the answers; nothing is saved until Confirm.
    receipt.addEventListener("click", () => {
        if (busy || !photo) return;
        read("/api/ai/actions/receipt/", {}, "The local AI is reading the receipt…", (result, chosen) => {
            document.dispatchEvent(new CustomEvent("alfred:proposal", {detail: {text: `Photo: ${chosen.name}`, proposal: result.proposal}}));
            status.textContent = "A spend card is ready above. Nothing is saved until you press Confirm.";
        });
    });
});
