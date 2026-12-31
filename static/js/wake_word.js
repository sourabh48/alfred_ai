// L3-WAKE: "Hey ALFRED" on this PC, off until switched on in Settings > Microphone and speakers (this browser only).
// The microphone stays open, but sound is checked only while it is louder than the room: a few seconds at a time go to
// ALFRED on this PC (/api/ai/speech/wake/), are checked in memory and never stored or sent anywhere else. After the wake
// word the question is recorded until you pause and turned into text by the local Whisper; only when that text holds
// "Hey ALFRED" is the rest asked on Ask ALFRED, which reads the answer aloud and listens once more. "Hey ALFRED, stop"
// interrupts; Mute closes the microphone. Listening pauses while a full-screen game or presentation has the screen.
// Voice never presses Confirm.
(() => {
    const ON = "alfred.wakeWord", MUTED = "alfred.wakeWord.muted", QUESTION = "alfred.voiceQuestion";
    // How the local Whisper writes "Hey ALFRED" (2026-12-18, synthetic voices): "Hey, Alfred", "Hey, I'll freed", "Hail
    // Freed", "Pay our free", "Hey, I'll for you", "Pay off read". A greeting, at most one short word, then "f" with "r" close
    // behind; "Hey Alfie", "Hey Albert" and "Hey everyone" fail. "Hi", "hello" and "okay" start too many ordinary sentences
    // ("Okay, so for dinner"), so those need the name itself.
    const PHRASE = /\b(?:hey|hay|hail|pay|(?:hi|hello|ok|okay)(?=[\s,.!]+al[\w']?f))\b[\s,.!]+(?!friends?\b)(?:[\w']{1,4}[\s,.!]+)?(?:[\w']*f[\w']{0,2}r(?:[aeiou][\w']*)?\b|[\w']*f[\w']*\s+r[\w']*)(?:[\s,.!]+(?:you|it)\b)?[\s,.!?]*/i;
    const STOP = /^\W*(?:stop|cancel|never ?mind|that'?s all|no thanks?|be quiet|quiet)\W*$/i;
    const CHUNK = 2048, LOUD = 0.012, PRE_ROLL = 0.4, WINDOW = 3.5, OVERLAP = 1.2, BURST_END = 0.6;
    const QUESTION_PAUSE = 1.3, QUESTION_WAIT = 3, QUESTION_MAX = 20, PAUSE_CHECK_MS = 20000;
    const has = key => { try { return localStorage.getItem(key) === "on"; } catch { return false; } };
    if (!navigator.mediaDevices?.getUserMedia || !window.AlfredVoice) return;

    const pill = document.createElement("div"), text = document.createElement("span"), mute = document.createElement("button");
    pill.className = "wake-pill"; pill.id = "wakeWordIndicator";
    text.setAttribute("role", "status"); text.setAttribute("aria-live", "polite");
    mute.type = "button"; mute.className = "wake-pill-mute";
    pill.append(Object.assign(document.createElement("span"), {className: "wake-dot", ariaHidden: "true"}), text, mute);
    const SAY = {
        listening: 'Listening for "Hey ALFRED"', awake: "Listening to your question", thinking: "Turning your question into text on this PC",
        muted: '"Hey ALFRED" is muted', paused: '"Hey ALFRED" paused for a full-screen app', blocked: "Microphone not allowed for ALFRED",
        unplugged: "No microphone found; ALFRED will try again", limit: "Voice limit reached for this hour. Please type your question",
        typed: "You have typed something here, so ALFRED stayed on this page. Open Ask ALFRED for the answer",
        missing: '"Hey ALFRED" needs the wake-word model: see Settings > Microphone and speakers',
    };
    // The ALFRED core: "listening" for "Hey ALFRED" is standby; after it, listening to the question and turning it into text.
    const CORE = {listening: "standby", awake: "listening", thinking: "thinking"};
    function show(state) {
        pill.dataset.state = state; text.textContent = SAY[state]; pill.hidden = false;
        document.dispatchEvent(new CustomEvent("alfred:voice-state", {detail: {state: CORE[state] || "idle", source: "wake"}}));
        mute.hidden = ["missing", "blocked", "unplugged"].includes(state);
        mute.textContent = state === "muted" ? "Unmute" : "Mute";
    }

    let stream = null, context = null, rate = 16000, mode = "idle", gone = false, starting = false, typed = false;
    // Words typed and not yet sent on this page must not be lost to a spoken question.
    document.addEventListener("input", event => { if (event.inputType && event.isTrusted && event.target.type !== "search") typed = true; }, true);
    document.addEventListener("submit", () => { typed = false; }, true);
    let recent = [], burst = null, quietFor = 0, after = null, question = null, heard = false, waited = 0, checking = false;
    const seconds = chunks => chunks.reduce((sum, chunk) => sum + chunk.length, 0) / rate;
    const level = chunk => Math.sqrt(chunk.reduce((sum, value) => sum + value * value, 0) / chunk.length);
    function tail(chunks, keep) {  // the last `keep` seconds of chunks
        const out = []; let total = 0;
        for (let index = chunks.length - 1; index >= 0 && total < keep * rate; index--) { out.unshift(chunks[index]); total += chunks[index].length; }
        return out;
    }
    // Plain fetch, not Alfred.fetchJSON: these quiet background checks must not flash the page's progress bar.
    async function call(url, body = null) {
        const response = await fetch(url, body ? {method: "POST", credentials: "same-origin", body,
            headers: {"Content-Type": "audio/wav", "X-CSRFToken": getCookie("csrftoken")}} : {credentials: "same-origin"});
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw Object.assign(new Error(data.detail || "The wake check failed."), {status: response.status});
        return data;
    }

    async function start() {
        if (stream || starting || gone) return;
        starting = true;
        let opened;
        try {
            try { opened = await navigator.mediaDevices.getUserMedia({audio: AlfredVoiceDevices.micConstraints()}); }
            catch (error) {  // the microphone picked in Settings was unplugged: use the default, as voice.js does
                if (error.name !== "OverconstrainedError" && error.name !== "NotFoundError") throw error;
                opened = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1, noiseSuppression: true, echoCancellation: true, autoGainControl: true}});
            }
        } catch (error) {
            if (!gone && !has(MUTED)) show(error.name === "NotFoundError" ? "unplugged" : "blocked");
            return;
        } finally { starting = false; }
        if (gone || has(MUTED)) { opened.getTracks().forEach(track => track.stop()); return; }  // muted while the browser was asking
        stream = opened;
        opened.getAudioTracks()[0]?.addEventListener("ended", () => { if (stream === opened) { stop("unplugged"); start(); } });
        try { context = new AudioContext({sampleRate: 16000}); } catch { context = new AudioContext(); }
        rate = context.sampleRate;
        const source = context.createMediaStreamSource(stream), processor = context.createScriptProcessor(CHUNK, 1, 1);
        processor.onaudioprocess = event => hear(new Float32Array(event.inputBuffer.getChannelData(0)));
        source.connect(processor); processor.connect(context.destination);
        await context.resume();
        if (stream !== opened) return;
        mode = "listening"; recent = []; burst = null; show("listening");
    }
    function stop(state) {
        if (question) document.dispatchEvent(new CustomEvent("alfred:voice-question", {detail: {text: ""}}));  // frees Ask ALFRED's follow-up
        stream?.getTracks().forEach(track => track.stop()); context?.close().catch(() => {});
        stream = context = null; mode = "idle"; burst = after = question = null; show(state);
    }

    function hear(chunk) {
        const loud = level(chunk) > LOUD, length = chunk.length / rate;
        if (mode === "question") {  // the core pulses with your voice while it hears the question
            document.dispatchEvent(new CustomEvent("alfred:voice-state", {detail: {state: "listening", level: level(chunk), source: "wake"}}));
            return collect(chunk, loud, length);
        }
        recent = tail([...recent, chunk], PRE_ROLL);
        if (after) after.push(chunk);  // a check is on its way: keep what follows, it may be the question
        if (mode !== "listening" || checking || AlfredVoice.listening) return;  // Ask ALFRED's own listening has the microphone
        if (!burst) { if (!loud) return; burst = [...recent]; quietFor = 0; return; }
        burst.push(chunk);
        quietFor = loud ? 0 : quietFor + length;
        if (quietFor >= BURST_END || seconds(burst) >= WINDOW) check(burst, quietFor >= BURST_END);
    }

    async function check(sound, ended) {
        checking = true; burst = null; after = [];
        let result = {};
        try {
            result = await call("/api/ai/speech/wake/", AlfredVoice.wav16k(sound, rate));
        } catch (error) {
            checking = false; after = null;
            if (error.status === 503) { gone = true; stop("missing"); }
            return;
        }
        const followed = after || []; after = null; checking = false;
        if (result.paused) { stop("paused"); return; }
        if (!result.wake) {  // still talking at the end of the window: check it again with some overlap, so no word is cut
            if (mode !== "listening") return;
            if (!ended) burst = [...tail(sound, OVERLAP), ...followed];
            else if (followed.some(chunk => level(chunk) > LOUD)) burst = followed;  // new speech began during the check
            quietFor = 0;
            return;
        }
        document.dispatchEvent(new CustomEvent("alfred:wake"));
        AlfredVoice.stopSpeaking();
        question = [...sound, ...followed];  // with the wake phrase: Whisper must hear it too
        heard = followed.some(chunk => level(chunk) > LOUD); waited = 0; quietFor = 0;
        mode = "question"; show("awake");
    }

    function collect(chunk, loud, length) {
        question.push(chunk); waited += length;
        if (loud) { heard = true; quietFor = 0; } else quietFor += length;
        if ((heard && quietFor >= QUESTION_PAUSE) || (!heard && waited >= QUESTION_WAIT) || seconds(question) >= QUESTION_MAX) ask();
    }

    async function ask() {
        const sound = question; question = null;
        mode = "thinking"; show("thinking");
        let words = "", limit = false;
        try { words = (await call("/api/ai/speech/transcribe/", AlfredVoice.wav16k(sound, rate))).text || ""; } catch (error) { limit = error.status === 429; }
        const phrase = PHRASE.exec(words);
        words = phrase ? words.slice(phrase.index + phrase[0].length).trim() : "";  // no "Hey ALFRED" heard: a wrong wake, ask nothing
        if (stream) { mode = "listening"; show(limit ? "limit" : "listening"); }
        if (STOP.test(words) && window.AlfredAlarm?.ringing) { AlfredAlarm.act("stop"); words = ""; }
        if (document.getElementById("intelligenceForm")) {
            document.dispatchEvent(new CustomEvent("alfred:voice-question", {detail: {text: words}}));
        } else if (words && !STOP.test(words)) {
            try { sessionStorage.setItem(QUESTION, words); } catch { return; }
            if (typed) { show("typed"); return; }
            location.assign("/ai/insights/");  // Ask ALFRED answers it with the usual local chat rules, sources and Confirm steps
        }
    }

    mute.addEventListener("click", () => {
        const muting = pill.dataset.state !== "muted";
        try { localStorage.setItem(MUTED, muting ? "on" : "off"); } catch {}
        if (muting) stop("muted"); else { show("listening"); start(); }
    });
    async function checkPause() {
        if (gone || has(MUTED)) return;
        try {
            const {paused} = await call("/api/ai/speech/wake/");
            if (paused) { if (stream || pill.hidden) stop("paused"); }
            else if (!stream) start();
        } catch {}
    }

    let release = null, timer = null;
    async function run() {
        if (!has(ON)) return;
        gone = false; pill.hidden = true; document.body.append(pill);  // shown once its state is known
        const state = await AlfredVoice.status();
        if (!state.wake) { gone = true; show("missing"); return; }
        if (has(MUTED)) show("muted"); else await checkPause();
        timer = setInterval(checkPause, PAUSE_CHECK_MS);
        return new Promise(resolve => { release = resolve; });  // keeps the lock below until switched off or the page closes
    }
    // One ALFRED tab or window listens at a time; another takes over when it closes.
    const begin = () => { if (navigator.locks) navigator.locks.request("alfred-wake-word", run); else run(); };
    document.addEventListener("alfred:wake-word", () => {  // the Settings switch, on this page
        if (has(ON)) { if (!pill.isConnected) begin(); return; }
        gone = true; clearInterval(timer); stop("muted"); pill.remove(); release?.(); release = null;
    });
    if (has(ON)) begin();
    window.AlfredWakeWord = {get state() { return pill.dataset.state || "off"; }};
})();
