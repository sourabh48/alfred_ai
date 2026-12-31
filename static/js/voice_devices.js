// Settings: pick the microphone and speakers ALFRED's voice uses on this PC (kept in this browser; voice.js reads them).
// ASSIST2-008: whether the offline voices are on this PC, and a download for the person who manages ALFRED here.
document.addEventListener("DOMContentLoaded", () => {
    const box = document.getElementById("voiceModels"), say = document.getElementById("voiceModelsStatus"), get = document.getElementById("voiceModelsGet");
    const better = document.getElementById("voiceModelsBetter"), betterHelp = document.getElementById("voiceModelsBetterHelp");
    const wake = document.getElementById("voiceModelsWake");
    if (!box) return;
    const url = "/api/settings/speech-models/";
    let timer = null;
    function show(data) {
        const job = data.job || {}, ready = data.listen && data.speak;
        box.hidden = false;
        clearTimeout(timer);
        timer = null;
        if (job.state === "downloading") {
            say.textContent = `Downloading ${job.wake ? '"Hey ALFRED"' : job.better ? "better listening" : "offline voices"}: ${job.done} of ${job.total} files.`;
            timer = setTimeout(load, 3000);
        } else if (ready) {
            say.textContent = "Offline voices are on this PC: ALFRED can listen and speak without the internet."
                + (data.better_listening ? " Better listening for Indian languages is on." : "") + (data.wake ? ' "Hey ALFRED" can be switched on below.' : "");
        } else if (job.state === "failed") {
            say.textContent = job.detail || "The voice download stopped.";
        } else {
            say.textContent = data.can_manage ? "Offline voices are not on this PC yet." : "Offline voices are not on this PC yet. The person who manages ALFRED here can download them.";
        }
        get.hidden = !data.can_manage || ready || job.state === "downloading";
        get.textContent = job.state === "failed" ? "Try the download again" : "Download offline voices (about 2 GB)";
        better.hidden = betterHelp.hidden = !data.can_manage || !ready || data.better_listening || job.state === "downloading";
        wake.hidden = !data.can_manage || !data.listen || data.wake || job.state === "downloading";
        if (job.state === "done" && job.wake) document.dispatchEvent(new CustomEvent("alfred:wake-model"));
    }
    async function load() {
        try { show(await Alfred.fetchJSON(url)); } catch (error) {
            box.hidden = false; say.textContent = error.message || "Voice status could not be loaded.";
            if (timer) timer = setTimeout(load, 15000);  // the voices are still downloading: keep asking
        }
    }
    const startDownload = (button, action) => button.addEventListener("click", async () => {
        button.disabled = true;
        try { show(await Alfred.fetchJSON(url, {method: "POST", body: JSON.stringify({action})})); }
        catch (error) { say.textContent = error.message || "The download could not start."; }
        finally { button.disabled = false; }
    });
    startDownload(get, "download");
    startDownload(better, "better_listening");
    startDownload(wake, "wake_word");
    load();
});
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), mic = $("voiceMic"), speaker = $("voiceSpeaker"), status = $("voiceDevicesStatus");
    if (!mic || !navigator.mediaDevices?.enumerateDevices) { if (status) status.textContent = "This browser cannot list microphones."; return; }
    const KEYS = {mic: "alfred.voice.mic", speaker: "alfred.voice.speaker"};
    const canPickSpeaker = "setSinkId" in AudioContext.prototype;
    const say = text => { status.textContent = text; };
    function fill(select, devices, saved, fallback) {
        select.replaceChildren(new Option(fallback, ""), ...devices.map((d, i) => new Option(d.label || `Device ${i + 1}`, d.deviceId)));
        select.value = devices.some(d => d.deviceId === saved) ? saved : "";
    }
    async function load() {
        const devices = await navigator.mediaDevices.enumerateDevices();
        const inputs = devices.filter(d => d.kind === "audioinput" && d.deviceId !== "default" && d.deviceId !== "communications");
        const outputs = devices.filter(d => d.kind === "audiooutput" && d.deviceId !== "default" && d.deviceId !== "communications");
        const named = inputs.some(d => d.label);
        $("voiceDevicesAllow").hidden = named;
        fill(mic, inputs, localStorage.getItem(KEYS.mic), "Windows default microphone");
        fill(speaker, outputs, localStorage.getItem(KEYS.speaker), "Windows default speakers");
        speaker.disabled = $("voiceSpeakerTest").disabled = false;
        if (!canPickSpeaker) { speaker.disabled = true; $("voiceSpeakerNote").hidden = false; }
        say(named ? "" : "Allow the microphone once to see the names of your devices.");
    }
    $("voiceDevicesAllow").addEventListener("click", async () => {
        try { (await navigator.mediaDevices.getUserMedia({audio: true})).getTracks().forEach(t => t.stop()); } catch { say("The microphone was not allowed. Allow it in the browser's site settings."); return; }
        load();
    });
    mic.addEventListener("change", () => { mic.value ? localStorage.setItem(KEYS.mic, mic.value) : localStorage.removeItem(KEYS.mic); say(`Listening with: ${mic.selectedOptions[0].text}.`); });
    speaker.addEventListener("change", () => { speaker.value ? localStorage.setItem(KEYS.speaker, speaker.value) : localStorage.removeItem(KEYS.speaker); say(`Talking through: ${speaker.selectedOptions[0].text}.`); });
    let testing = null;
    $("voiceMicTest").addEventListener("click", async () => {
        if (testing) { testing(); return; }
        let stream;
        try { stream = await navigator.mediaDevices.getUserMedia({audio: AlfredVoiceDevices.micConstraints()}); } catch { say("That microphone could not be opened."); return; }
        const context = new AudioContext(), analyser = context.createAnalyser(), data = new Float32Array(analyser.fftSize), meter = $("voiceMicLevel");
        context.createMediaStreamSource(stream).connect(analyser);
        meter.hidden = false; $("voiceMicTest").textContent = "Stop test"; say("Speak: the bar should move well past a quarter.");
        let peak = 0, frame;
        const tick = () => { analyser.getFloatTimeDomainData(data); const rms = Math.sqrt(data.reduce((s, v) => s + v * v, 0) / data.length);
            meter.value = Math.min(1, rms * 8); peak = Math.max(peak, rms); frame = requestAnimationFrame(tick); };
        tick();
        const stop = testing = () => { cancelAnimationFrame(frame); stream.getTracks().forEach(t => t.stop()); context.close(); testing = null;
            meter.hidden = true; $("voiceMicTest").textContent = "Test microphone";
            say(peak > 0.02 ? "This microphone hears you well." : peak > 0.004 ? "This microphone hears you, but quietly: move closer or raise its level in Windows." : "This microphone heard almost nothing: pick another one."); };
        setTimeout(() => { if (testing === stop) stop(); }, 8000);
    });
    $("voiceSpeakerTest").addEventListener("click", async () => {
        if (window.AlfredVoice) { say("Playing a test…"); try { await AlfredVoice.speak("Hello, this is ALFRED. You should hear me on these speakers."); say(""); } catch (error) { say(error.message); } return; }
        const context = new AudioContext(); await AlfredVoiceDevices.useSpeaker(context);
        const tone = context.createOscillator(); tone.connect(context.destination); tone.start(); setTimeout(() => { tone.stop(); context.close(); }, 600);
    });
    // L3-WAKE: "Hey ALFRED" for this PC and browser, off until switched on; static/js/wake_word.js does the listening.
    const wake = $("wakeWordSwitch");
    wake.checked = localStorage.getItem("alfred.wakeWord") === "on";
    const help = $("wakeWordHelp").textContent;
    const ready = ok => { wake.disabled = !ok && !wake.checked; if (!wake.disabled) $("wakeWordHelp").textContent = help; };
    window.AlfredVoice?.status().then(state => {
        ready(state.wake);
        if (!wake.disabled) return;
        $("wakeWordHelp").textContent = state.listen ? '"Hey ALFRED" needs its small offline model: press Download "Hey ALFRED" above.'
            : '"Hey ALFRED" needs the offline voices above first.';
    });
    document.addEventListener("alfred:wake-model", () => ready(true));
    wake.addEventListener("change", () => {
        localStorage.setItem("alfred.wakeWord", wake.checked ? "on" : "off"); localStorage.removeItem("alfred.wakeWord.muted");
        document.dispatchEvent(new CustomEvent("alfred:wake-word"));
        say(wake.checked ? 'Listening for "Hey ALFRED" on this PC. The indicator at the bottom left shows it, with Mute.' : '"Hey ALFRED" is off.');
    });
    const follow = $("followUpSwitch");
    follow.checked = localStorage.getItem("alfred.followUp") !== "off";
    follow.addEventListener("change", () => {
        localStorage.setItem("alfred.followUp", follow.checked ? "on" : "off");
        say(follow.checked ? "ALFRED listens a few seconds after a spoken answer." : "ALFRED stops listening after a spoken answer.");
    });
    navigator.mediaDevices.addEventListener?.("devicechange", load);
    load().catch(() => say("This browser cannot list microphones."));
});
