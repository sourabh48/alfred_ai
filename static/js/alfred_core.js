// The ALFRED core (owner brief 2026-12-18): one mark that shows what voice is doing (ready, waiting for "Hey ALFRED",
// listening, reading your records, thinking or speaking; on Home also engine down or a review waiting) and pulses with the loudness of the voice it hears or speaks. On Home it is the centre
// of the Command Centre; on other pages a small one appears only while ALFRED listens, thinks or speaks. Its state is also
// written as text for screen readers. Only CSS transforms and opacity move, and nothing moves with reduced motion.
(() => {
    const SAY = {idle: "ALFRED is ready", standby: 'Waiting for "Hey ALFRED"', listening: "ALFRED is listening",
        thinking: "ALFRED is thinking", speaking: "ALFRED is speaking", retrieving: "ALFRED is reading your records",
        down: "The local AI engine is not answering"};
    const MARK = '<svg viewBox="0 0 32 32" focusable="false"><path d="M16 3 29 28h-6.2L16 14.6 9.2 28H3Z"/><path d="M12.4 23.2h7.2L16 16.4Z" opacity=".55"/></svg>';
    const ring = (radius, cls) => `<div class="core-ring ${cls}"><svg viewBox="0 0 200 200" focusable="false"><circle cx="100" cy="100" r="${radius}"/></svg></div>`;
    const PARTS = `<div class="core-art" aria-hidden="true"><div class="core-halo"></div>${ring(92, "core-ticks")}${ring(76, "core-arcs")}${ring(62, "core-track")}`
        + `<div class="core-heart"><div class="core-glow"></div><div class="core-mark">${MARK}</div></div></div>`;
    const ACTIVE = ["listening", "retrieving", "thinking", "speaking"];
    let state = "idle", armed = false, float = null, engine = null, waiting = 0;
    // At rest, what matters most shows: a dead engine is never "ready", then a review waiting for the owner's OK.
    const resting = () => engine === false ? "down" : waiting ? "confirm" : armed ? "standby" : "idle";
    const say = shown => shown === "confirm" ? `${waiting} review${waiting === 1 ? "" : "s"} waiting for your OK` : SAY[shown];

    function cores() {
        const home = document.getElementById("homeCore");
        if (!home && !float && ACTIVE.includes(state)) {  // other pages: a small core, made the first time voice is used
            float = document.createElement("div");
            float.className = "alfred-core alfred-core-float"; float.dataset.alfredCore = "";
            float.innerHTML = PARTS + '<p class="core-status" role="status" aria-live="polite"></p>';
            document.body.append(float);
        }
        document.querySelectorAll("[data-alfred-core]").forEach(core => { if (!core.querySelector(".core-art")) core.insertAdjacentHTML("afterbegin", PARTS); });
        return document.querySelectorAll("[data-alfred-core]");
    }

    function show(level) {
        const shown = state === "idle" ? resting() : state;
        cores().forEach(core => {
            core.dataset.state = shown;
            const status = core.querySelector(".core-status") || document.getElementById(core.dataset.statusId || "");
            if (status && status.textContent !== say(shown)) status.textContent = say(shown);
            if (core === float) core.hidden = !ACTIVE.includes(shown);
            // Loudness 0..~0.3 from the voice; the square root makes quiet speech still visible.
            core.style.setProperty("--level", ACTIVE.includes(shown) ? Math.min(1, Math.sqrt(level || 0) * 2.5).toFixed(2) : "0");
        });
    }

    document.addEventListener("alfred:voice-state", event => {
        const detail = event.detail || {};
        if (detail.state === "standby") { armed = true; state = "idle"; }
        else if (detail.source === "wake" && detail.state === "idle") { armed = false; state = "idle"; }
        else if (SAY[detail.state]) state = detail.state;
        show(detail.level);
    });
    // Ask ALFRED's own Speak: the microphone's loudness while it listens.
    document.addEventListener("alfred:voice-level", event => { if (state === "listening") show(event.detail?.done ? 0 : event.detail?.level); });
    document.addEventListener("alfred:engine", event => { engine = event.detail.online; show(0); });
    document.addEventListener("alfred:reviews", event => { waiting = event.detail.waiting; show(0); });
    document.addEventListener("DOMContentLoaded", () => show(0));
    window.AlfredCore = {get state() { return state === "idle" ? resting() : state; }};
})();
