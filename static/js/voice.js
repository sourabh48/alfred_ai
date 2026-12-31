// AI-18: offline voice for any page. Whisper hears and Piper speaks on this PC; the audio is never stored or sent anywhere.
// The microphone is on only while listening, which ends by itself after a short pause, on stop(), or after 30 seconds.
// The microphone and speakers picked in Settings (this browser only); a device that was unplugged falls back to the default.
window.AlfredVoiceDevices = {
    micConstraints() {
        const id = localStorage.getItem("alfred.voice.mic");
        return {...(id ? {deviceId: {exact: id}} : {}), channelCount: 1, noiseSuppression: true, echoCancellation: true, autoGainControl: true};
    },
    async useSpeaker(context) {
        const id = localStorage.getItem("alfred.voice.speaker");
        if (id && context.setSinkId) await context.setSinkId(id).catch(() => {});
    },
};

window.AlfredVoice = (() => {
    // Browser noise suppression leaves a room near 0.005 RMS; quiet speech is above 0.015.
    const SPEECH_RMS = 0.015, CHUNK = 4096, PAUSE_CHUNKS = 5, NOTHING_HEARD_MS = 8000, MAX_MS = 30000, PIECE = 580;  // 5 chunks ≈ 1.3 s at 16 kHz
    let state = null, player = null, recording = null, skip = null;
    // The ALFRED core (alfred_core.js) follows this: idle, listening, thinking or speaking, with a loudness number only.
    const announce = (name, level) => document.dispatchEvent(new CustomEvent("alfred:voice-state", {detail: {state: name, level}}));

    function status() {
        state = state || Alfred.fetchJSON("/api/ai/speech/status/").catch(() => ({listen: false, speak: false}));
        return state;
    }

    // The offline voice reads up to 600 characters at a time; split at sentence ends so each piece sounds whole.
    function pieces(text) {
        const out = [];
        let current = "";
        for (const sentence of String(text || "").replace(/\s+/g, " ").match(/[^.!?]+[.!?]*\s*/g) || []) {
            if (current && (current + sentence).length > PIECE) { out.push(current.trim()); current = ""; }
            current += sentence.slice(0, PIECE);
        }
        if (current.trim()) out.push(current.trim());
        return out;
    }

    async function audio(text) {
        const response = await fetch("/api/ai/speech/speak/", {method: "POST", credentials: "same-origin",
            headers: {"Content-Type": "application/json", "X-CSRFToken": getCookie("csrftoken")}, body: JSON.stringify({text})});
        if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "The offline voice could not read this.");
        return response.arrayBuffer();
    }

    // While ALFRED talks, on every page: this button above the small core, or Escape, stops the voice.
    const hush = Object.assign(document.createElement("button"), {type: "button", id: "voiceStop", className: "wake-pill voice-stop", textContent: "Stop talking"});
    hush.addEventListener("click", () => stopSpeaking());
    document.addEventListener("keydown", event => { if (event.key === "Escape") stopSpeaking(); });

    function stopSpeaking() {
        if (player) { player.close().catch(() => {}); player = null; hush.remove(); announce("idle"); skip?.(); }
    }

    // Resolves true when everything was read, or false when it was stopped.
    async function speak(text) {
        stopSpeaking();
        const parts = pieces(text);
        if (!parts.length) return;
        // Web Audio plays the WAV without a blob: URL, which the page's Content Security Policy blocks.
        const context = player = new AudioContext();
        // Only once sound really plays: a browser holds it back until the page is first touched.
        context.onstatechange = () => { if (player === context && context.state === "running") document.body.append(hush); };
        try { return await play(context, parts); }
        catch (error) { if (player === context) stopSpeaking(); throw error; }
    }

    // The next piece is made while the current one plays.
    async function play(context, parts) {
        await AlfredVoiceDevices.useSpeaker(context);
        // ALFRED's own voice goes through an analyser so the core can pulse with it; read ~15 times a second, not every frame.
        const analyser = context.createAnalyser(), wave = new Float32Array(512);
        analyser.fftSize = 512; analyser.connect(context.destination);
        announce("speaking", 0);
        const meter = setInterval(() => {
            if (player !== context) { clearInterval(meter); return; }
            analyser.getFloatTimeDomainData(wave);
            announce("speaking", Math.sqrt(wave.reduce((sum, value) => sum + value * value, 0) / wave.length));
        }, 66);
        let next = audio(parts[0]);
        for (let index = 0; index < parts.length; index++) {
            const data = await next;
            if (player !== context) return false;
            if (index + 1 < parts.length) next = audio(parts[index + 1]);
            const sound = context.createBufferSource();
            sound.buffer = await context.decodeAudioData(data);
            sound.connect(analyser);
            if (player !== context) return false;
            await new Promise(resolve => { skip = sound.onended = resolve; sound.start(); });
            if (player !== context) return false;
        }
        stopSpeaking();
        return true;
    }

    function wav16k(chunks, rate) {
        const total = chunks.reduce((sum, chunk) => sum + chunk.length, 0), input = new Float32Array(total);
        let at = 0; chunks.forEach(chunk => { input.set(chunk, at); at += chunk.length; });
        const length = Math.floor(total * 16000 / rate), view = new DataView(new ArrayBuffer(44 + length * 2));
        const tag = (offset, value) => [...value].forEach((char, index) => view.setUint8(offset + index, char.charCodeAt(0)));
        tag(0, "RIFF"); view.setUint32(4, 36 + length * 2, true); tag(8, "WAVE"); tag(12, "fmt "); view.setUint32(16, 16, true);
        view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, 16000, true); view.setUint32(28, 32000, true);
        view.setUint16(32, 2, true); view.setUint16(34, 16, true); tag(36, "data"); view.setUint32(40, length * 2, true);
        // Fallback only when the browser refuses a 16 kHz context: nearest-sample downsampling.
        for (let i = 0; i < length; i++) view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, input[Math.floor(i * rate / 16000)] || 0)) * 0x7fff, true);
        return new Blob([view], {type: "audio/wav"});
    }

    // Records until a pause after speech, stop(), or the time limit, then returns the words ("" when nothing was said).
    // onStage("listening" | "transcribing") lets the page show what is happening. An aborted signal cancels this capture
    // only (also while the microphone prompt is still open): nothing more is recorded or transcribed and "" is returned.
    async function listen(onStage = () => {}, signal = null) {
        stopSpeaking();
        // The browser's own free noise suppression and echo cancellation clean the voice before Whisper hears it.
        let stream;
        try { stream = await navigator.mediaDevices.getUserMedia({audio: AlfredVoiceDevices.micConstraints()}); }
        catch (error) {  // the picked microphone is unplugged: use the default rather than fail
            if (error.name !== "OverconstrainedError" && error.name !== "NotFoundError") throw error;
            stream = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1, noiseSuppression: true, echoCancellation: true, autoGainControl: true}});
        }
        if (signal?.aborted) { stream.getTracks().forEach(track => track.stop()); return ""; }
        // A 16 kHz context lets the browser resample with filtering; naive downsampling garbled words.
        let context; try { context = new AudioContext({sampleRate: 16000}); } catch { context = new AudioContext(); }
        const source = context.createMediaStreamSource(stream), processor = context.createScriptProcessor(CHUNK, 1, 1), chunks = [];
        let heard = false, quiet = 0, finish;
        const done = new Promise(resolve => { finish = resolve; });
        processor.onaudioprocess = event => {
            const samples = new Float32Array(event.inputBuffer.getChannelData(0));
            chunks.push(samples);
            const level = Math.sqrt(samples.reduce((sum, value) => sum + value * value, 0) / samples.length);
            if (level > SPEECH_RMS) { heard = true; quiet = 0; } else if (heard && ++quiet >= PAUSE_CHUNKS) finish("pause");
            document.dispatchEvent(new CustomEvent("alfred:voice-level", {detail: {level}}));  // drives .voice-wave; only a loudness number
        };
        source.connect(processor); processor.connect(context.destination); await context.resume();
        const current = recording = {finish};
        signal?.addEventListener("abort", () => finish("cancelled"), {once: true});
        const limits = [setTimeout(() => finish("limit"), MAX_MS), setTimeout(() => { if (!heard) finish("silence"); }, NOTHING_HEARD_MS)];
        onStage("listening"); announce("listening", 0);
        const reason = await done;
        document.dispatchEvent(new CustomEvent("alfred:voice-level", {detail: {level: 0, done: true}}));
        limits.forEach(clearTimeout);
        if (recording === current) recording = null;
        stream.getTracks().forEach(track => track.stop());
        const rate = context.sampleRate; await context.close();
        if (reason === "silence" || reason === "cancelled") { announce("idle"); return ""; }
        onStage("transcribing"); announce("thinking");
        try {
            const result = await Alfred.fetchJSON("/api/ai/speech/transcribe/", {method: "POST", headers: {"Content-Type": "audio/wav"}, body: wav16k(chunks, rate)});
            return (result.text || "").trim();
        } finally { announce("idle"); }
    }

    return {
        status, speak, stopSpeaking, listen, wav16k,
        get listening() { return Boolean(recording); },
        get speaking() { return Boolean(player); },
        stop() { if (recording) recording.finish("stopped"); },
    };
})();

// Live waveform beside a Speak button: each .voice-wave shows the last few loudness readings while the microphone is on.
document.addEventListener("alfred:voice-level", event => {
    document.querySelectorAll(".voice-wave").forEach(wave => {
        const bars = [...wave.children];
        wave.hidden = Boolean(event.detail.done);
        if (event.detail.done) { bars.forEach(bar => bar.style.setProperty("--level", "0.15")); return; }
        bars.slice(0, -1).forEach((bar, index) => bar.style.setProperty("--level", bars[index + 1].style.getPropertyValue("--level") || "0.15"));
        bars.at(-1).style.setProperty("--level", String(Math.max(0.15, Math.min(1, Math.sqrt(event.detail.level) * 3))));
    });
});
