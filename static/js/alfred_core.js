// The ALFRED core (owner brief 2026-12-18): one mark that shows what voice is doing (ready, waiting for "Hey ALFRED",
// listening, reading your records, thinking or speaking; on Home also engine down or a review waiting) and pulses with the loudness of the voice it hears or speaks. On Home it is the centre
// of the Command Centre, on Ask ALFRED it sits beside the title, and elsewhere a small one appears only while ALFRED listens,
// thinks or speaks. Its state is also written as text for screen readers.
// The picture (owner 2026-12-23, "like JARVIS"): glowing segmented rings turning against each other, a turning globe of
// light, and a ring that rises with the voice, drawn on one canvas. It rests at about 20 pictures a second and stops altogether
// off screen, in a hidden tab, behind another window while nothing is happening, and with reduced motion (one still picture).
(() => {
    const SAY = {idle: "ALFRED is ready", standby: 'Waiting for "Hey ALFRED"', listening: "ALFRED is listening",
        thinking: "ALFRED is thinking", speaking: "ALFRED is speaking", retrieving: "ALFRED is reading your records",
        down: "The local AI engine is not answering"};
    const MARK = '<svg viewBox="0 0 32 32" focusable="false"><path d="M16 3 29 28h-6.2L16 14.6 9.2 28H3Z"/><path d="M12.4 23.2h7.2L16 16.4Z" opacity=".55"/></svg>';
    const PARTS = `<div class="core-art" aria-hidden="true"><div class="core-halo"></div><canvas class="core-canvas"></canvas>`
        + `<div class="core-heart"><div class="core-mark">${MARK}</div></div></div>`;
    const ACTIVE = ["listening", "retrieving", "thinking", "speaking"];
    const TAU = Math.PI * 2, still = matchMedia("(prefers-reduced-motion: reduce)");
    // How each state feels: turning speed, brightness, the globe's spin, waves going out (+) or in (-), and a radar sweep.
    const MOOD = {idle: [1, .82, .4, 0, 0], standby: [1.3, .72, .45, 0, 0], confirm: [.8, .8, .3, .35, 0], down: [0, .3, 0, 0, 0],
        listening: [1.8, .95, .7, -.8, 0], retrieving: [2.4, .9, 1.2, 0, 1], thinking: [5, 1, 2.6, 0, 0], speaking: [2, 1, .9, .9, 0]};
    // Segmented rings: radius, width, turns a minute, start and length of each piece in parts of a turn, second colour?
    const RINGS = [[.86, .016, 1.1, [[0, .3], [.34, .04], [.42, .22], [.7, .26]], 0], [.77, .05, -1.7, [[.02, .13], [.17, .03], [.5, .17], [.69, .02], [.73, .02]], 1],
        [.69, .012, 2.6, [[0, .45], [.55, .1], [.7, .06]], 0], [.61, .032, -3.4, [[.1, .09], [.36, .2], [.8, .12]], 0]];
    // An even spread of points over a ball (the golden-angle spiral).
    const GLOBE = Array.from({length: 150}, (_, i) => { const y = 1 - 2 * (i + .5) / 150, r = Math.sqrt(1 - y * y), a = i * 2.39996; return [Math.cos(a) * r, y, Math.sin(a) * r]; });
    let behind = !document.hasFocus();
    const paints = new Map();  // core element -> its picture

    function painter(core) {
        const canvas = core.querySelector(".core-canvas"), ctx = canvas.getContext("2d");
        const now = [...MOOD.idle], waves = [];
        let turn = 0, spin = 0, clock = 0, level = 0, last = 0, frame = 0, nap = 0, seen = true, born = null, colours = null, wave = 0, size = 0;
        const small = () => size < 90;
        const readColours = () => {
            const css = getComputedStyle(core);
            colours = {a: css.getPropertyValue("--core-a").trim(), b: css.getPropertyValue("--core-b").trim(), dark: document.documentElement.dataset.theme === "dark"};
        };
        const arc = (r, width, from, to, colour, alpha) => {
            ctx.globalAlpha = alpha; ctx.strokeStyle = colour; ctx.lineWidth = width;
            ctx.beginPath(); ctx.arc(0, 0, r, from, to); ctx.stroke();
        };
        const glow = (r, width, from, to, colour, alpha) => {  // a wide faint stroke under a thin bright one: cheaper than a blur
            if (colours.dark) arc(r, width * 3.2, from, to, colour, alpha * .16);
            arc(r, width, from, to, colour, alpha);
        };
        function draw() {
            const box = canvas.clientWidth, dpr = Math.min(devicePixelRatio || 1, 2);
            if (!box) return;
            if (canvas.width !== Math.round(box * dpr)) { canvas.width = canvas.height = Math.round(box * dpr); }
            size = box;
            if (!colours) readColours();
            const {a, b, dark} = colours, R = box / 2, bright = now[1], up = still.matches ? 1 : Math.min(1, (clock - born) / .9);
            const open = 1 - (1 - up) ** 3;  // the first second: the rings sweep open
            ctx.setTransform(dpr, 0, 0, dpr, dpr * R, dpr * R); ctx.clearRect(-R, -R, box, box);
            ctx.globalCompositeOperation = dark ? "lighter" : "source-over"; ctx.lineCap = "butt";
            // Tick marks round the edge, brighter where a light runs past them.
            if (!small()) {
                const light = (clock * .09 * Math.max(now[0], .2)) % 1, count = Math.ceil(96 * open);
                const tick = i => { const angle = i / 96 * TAU - TAU / 4, x = Math.cos(angle) * R, y = Math.sin(angle) * R, from = i % 8 ? .94 : .91; ctx.moveTo(x * from, y * from); ctx.lineTo(x * .97, y * .97); };
                ctx.strokeStyle = b; ctx.lineWidth = 1.2; ctx.globalAlpha = bright * .34;
                ctx.beginPath(); for (let i = 0; i < count; i++) tick(i); ctx.stroke();
                if (now[0] > .02) for (let k = 0; k < 9; k++) {
                    const i = (Math.floor(light * 96) - k + 96) % 96;
                    if (i < count) { ctx.globalAlpha = bright * .7 * (1 - k / 9); ctx.beginPath(); tick(i); ctx.stroke(); }
                }
            }
            // The segmented rings, each turning its own way.
            RINGS.forEach(([r, width, speed, pieces, second], n) => {
                if (small() && n % 2 === 0) return;
                const at = turn * speed / 60 * TAU + n, w = Math.max(1, R * width * (small() ? 1.8 : 1));
                pieces.forEach(([from, length]) => glow(R * r, w, at + from * TAU, at + (from + length * open) * TAU, second ? a : b, bright * (second ? .9 : .75)));
            });
            // The voice: bars that rise with its loudness and rest as a fine dotted ring.
            const bars = small() ? 30 : 72;
            ctx.strokeStyle = b; ctx.lineWidth = small() ? 1.4 : 2; ctx.globalAlpha = bright * .8;
            ctx.beginPath();
            for (let i = 0; i < bars; i++) {
                const angle = i / bars * TAU, sway = .55 + .45 * Math.sin(i * 1.7 + clock * 9) * Math.sin(i * .6 - clock * 5), tall = R * (.012 + .13 * level * sway);
                ctx.moveTo(Math.cos(angle) * R * .5, Math.sin(angle) * R * .5); ctx.lineTo(Math.cos(angle) * (R * .5 + tall), Math.sin(angle) * (R * .5 + tall));
            }
            ctx.stroke();
            // The globe of light around the mark; points at the back are fainter and smaller.
            if (!small()) {
                const s = Math.sin(spin), c = Math.cos(spin), tilt = .42, ts = Math.sin(tilt), tc = Math.cos(tilt), ball = R * (.41 + level * .035) * open;
                ctx.fillStyle = b;
                for (const [x, y, z] of GLOBE) {
                    const px = x * c + z * s, pz = z * c - x * s, py = y * tc - pz * ts, depth = (pz * tc + y * ts + 1) / 2, dot = .7 + 1.7 * depth;
                    ctx.globalAlpha = Math.min(1, bright * (.2 + .95 * depth * depth));
                    ctx.fillRect(px * ball - dot / 2, py * ball - dot / 2, dot, dot);
                }
            }
            // Reading records: a radar sweep. Listening and speaking: waves running in and out.
            if (now[4] > .02) for (let i = 0; i < 14; i++) arc(R * .69, R * .36, spin * 2 - (i + 1) * .05, spin * 2 - i * .05, b, .16 * now[4] * (1 - i / 14));
            waves.forEach(at => { const t = now[3] < 0 ? 1 - at : at; arc(R * (.5 + .46 * t), 1.5, 0, TAU, b, .5 * Math.abs(now[3]) * (1 - at)); });
            ctx.globalAlpha = 1;
        }
        function step(time) {
            frame = 0;
            const passed = time - last;
            if (passed >= 15) {
                const dt = Math.min(passed / 1000, .1); last = time; clock += dt;
                born ??= clock;
                const goal = MOOD[core.dataset.state] || MOOD.idle, ease = 1 - Math.exp(-dt * 5);
                goal.forEach((value, i) => { now[i] += (value - now[i]) * ease; });
                level += ((Number(core.style.getPropertyValue("--level")) || 0) - level) * (1 - Math.exp(-dt * 14));
                turn += dt * now[0]; spin += dt * now[2];
                wave += dt * Math.abs(now[3]); if (wave > .75) { wave = 0; waves.push(0); }
                for (let i = waves.length - 1; i >= 0; i--) { waves[i] += dt * .7; if (waves[i] >= 1) waves.splice(i, 1); }
                draw();
            }
            next();
        }
        const moving = () => !still.matches && seen && !core.hidden && !document.hidden && (!behind || ACTIVE.includes(core.dataset.state))
            && !(core.dataset.state === "down" && now[0] < .02);
        function next() {  // at rest it sleeps between pictures, so the browser has nothing to do meanwhile
            if (frame || nap || !moving()) return;
            if (ACTIVE.includes(core.dataset.state) || clock - born < 1) frame = requestAnimationFrame(step);
            else nap = setTimeout(() => { nap = 0; if (moving()) frame = requestAnimationFrame(step); }, 40);
        }
        function refresh() {  // something changed: move on, or show it as one still picture
            if (moving()) {
                if (ACTIVE.includes(core.dataset.state)) { clearTimeout(nap); nap = 0; }
                if (!frame && !nap) { last = performance.now(); next(); }
                return;
            }
            if (still.matches) { MOOD[core.dataset.state]?.forEach((value, i) => { now[i] = value; }); waves.length = 0; level = 0; }
            born ??= clock - 1;
            draw();
        }
        new IntersectionObserver(entries => { seen = entries.at(-1).isIntersecting; refresh(); }).observe(canvas);
        new ResizeObserver(refresh).observe(canvas);
        return {refresh, recolour() { colours = null; refresh(); }};
    }

    const every = what => paints.forEach(paint => paint[what]());
    still.addEventListener("change", () => every("refresh"));
    // Behind another window (a game, a film) the resting core and the moving sky hold still; CSS pauses the sky.
    document.documentElement.classList.toggle("is-behind", behind);
    ["focus", "blur"].forEach(name => window.addEventListener(name, () => {
        behind = name === "blur"; document.documentElement.classList.toggle("is-behind", behind); every("refresh");
    }));
    document.addEventListener("visibilitychange", () => every("refresh"));
    new MutationObserver(() => every("recolour")).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme", "data-accent"]});

    let state = "idle", armed = false, float = null, engine = null, waiting = 0;
    // At rest, what matters most shows: a dead engine is never "ready", then a review waiting for the owner's OK.
    const resting = () => engine === false ? "down" : waiting ? "confirm" : armed ? "standby" : "idle";
    const say = shown => shown === "confirm" ? `${waiting} review${waiting === 1 ? "" : "s"} waiting for your OK` : SAY[shown];

    function cores() {
        const own = document.querySelector("[data-alfred-core]:not(.alfred-core-float)");
        if (!own && !float && ACTIVE.includes(state)) {  // other pages: a small core, made the first time voice is used
            float = document.createElement("div");
            float.className = "alfred-core alfred-core-float"; float.dataset.alfredCore = "";
            float.innerHTML = PARTS + '<p class="core-status" role="status" aria-live="polite"></p>';
            document.body.append(float);
        }
        document.querySelectorAll("[data-alfred-core]").forEach(core => { 
            if (!core.querySelector(".core-art")) core.insertAdjacentHTML("afterbegin", PARTS);
            if (!paints.has(core)) paints.set(core, painter(core));
        });
        return document.querySelectorAll("[data-alfred-core]");
    }

    function show(level) {
        const shown = state === "idle" ? resting() : state;
        cores().forEach(core => {
            const changed = core.dataset.state !== shown;
            core.dataset.state = shown;
            const status = core.querySelector(".core-status") || document.getElementById(core.dataset.statusId || "");
            if (status && status.textContent !== say(shown)) status.textContent = say(shown);
            if (core === float) core.hidden = !ACTIVE.includes(shown);
            // Loudness 0..~0.3 from the voice; the square root makes quiet speech still visible.
            core.style.setProperty("--level", ACTIVE.includes(shown) ? Math.min(1, Math.sqrt(level || 0) * 2.5).toFixed(2) : "0");
            if (changed) paints.get(core).recolour(); else paints.get(core).refresh();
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
