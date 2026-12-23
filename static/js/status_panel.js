// Automations page: this PC's meters and the activity log (on Home until 2026-12-23).
(() => {
    const $ = id => document.getElementById(id);
    // HUD (owner briefs 2026-12-18 and 2026-12-22). PC meters every 5 s; activity, AI speed and job health every minute.
    // Only while the page is visible, one request at a time. What cannot be read says Unknown.
    const meters = $("hudMeters");
    if (meters) {
        const UNKNOWN = "Unknown";
        const put = (key, text, percent = null, level = null) => {
            const row = meters.querySelector(`[data-meter="${key}"]`), bar = row.querySelector(".hud-bar i");
            row.querySelector(".hud-meter-value").textContent = text ?? UNKNOWN;
            if (bar) { bar.parentElement.hidden = percent == null; bar.style.transform = `scaleX(${Math.min(percent ?? 0, 100) / 100})`; }
            row.dataset.level = level ?? (percent == null ? "" : percent >= 90 ? "high" : percent >= 75 ? "mid" : "low");
        };
        const showPC = pc => {
            put("cpu", pc.cpu == null ? null : `${pc.cpu}%`, pc.cpu);
            put("memory", pc.memory == null ? null : `${pc.memory}% of ${pc.memory_total_gb} GB`, pc.memory);
            put("gpu", pc.gpu == null ? null : `${pc.gpu}%`, pc.gpu);
            put("vram", pc.vram_used_gb == null ? null : pc.vram_total_gb ? `${pc.vram_used_gb} of ${pc.vram_total_gb} GB` : `${pc.vram_used_gb} GB used`,
                pc.vram_used_gb != null && pc.vram_total_gb ? 100 * pc.vram_used_gb / pc.vram_total_gb : null);
            put("disk", pc.disk == null ? null : `${pc.disk}% used, ${pc.disk_free_gb} GB free`, pc.disk);
            put("engine", pc.engine ? "Online" : "Not answering", null, pc.engine ? "low" : "high");
            put("model", !pc.engine ? null : pc.loaded.length ? `${pc.loaded.join(", ")}${pc.gpu_gb ? ` (${pc.gpu_gb} GB)` : ""}` : "None right now");
            $("hudDiagnose").hidden = pc.engine;
        };
        const showAI = ai => {
            put("first", ai.first_answer_s == null ? "Not measured yet" : `${ai.first_answer_s} s`);
            put("speed", ai.words_speed == null ? "Not measured yet" : `${ai.words_speed} tokens a second`);
            put("jobs", ai.jobs_never === ai.jobs ? "None has run yet" : `${ai.jobs_ok} of ${ai.jobs}${ai.jobs_missed ? `, ${ai.jobs_missed} missed` : ""}${ai.jobs_failed ? `, ${ai.jobs_failed} failed` : ""}`, null, ai.jobs_missed || ai.jobs_failed ? "mid" : "");
        };
        const when = iso => {
            const at = new Date(iso), today = new Date().toDateString() === at.toDateString();
            return today ? at.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", hourCycle: "h23"}) : at.toLocaleDateString([], {day: "numeric", month: "short"});
        };
        const log = $("hudActivityList");
        const showActivity = rows => {
            log.replaceChildren(...(rows.length ? rows.map(row => {
                const item = document.createElement("li"), link = document.createElement("a"), time = document.createElement("time");
                item.dataset.kind = row.kind; time.dateTime = row.at; time.textContent = when(row.at);
                link.href = row.url; link.textContent = row.text;
                item.append(time, link);
                return item;
            }) : [Object.assign(document.createElement("li"), {className: "hud-empty", textContent: "Nothing has happened yet."})]));
            log.setAttribute("aria-busy", "false");
        };
        let activityAt = 0, busy = false;
        const poll = async () => {
            if (document.hidden || busy) return;
            busy = true;
            try {
                const data = await Alfred.fetchJSON(`/api/home/hud/${Date.now() - activityAt > 60000 ? "?activity=1" : ""}`);
                showPC(data.pc);
                $("hudMetersNote").textContent = "Read from this PC every few seconds while this page is open.";
                if (data.activity) { activityAt = Date.now(); showActivity(data.activity); showAI(data.ai); }
            } catch (error) {  // old readings are not left standing as if they were current
                meters.querySelectorAll("[data-meter]").forEach(row => put(row.dataset.meter, null));
                $("hudMetersNote").textContent = "This PC's figures could not be read just now. ALFRED tries again every few seconds.";
                if (log.getAttribute("aria-busy") === "true") {
                    log.replaceChildren(Object.assign(document.createElement("li"), {className: "hud-empty", textContent: "Activity could not be read just now."}));
                }
            } finally { busy = false; }
        };
        poll(); setInterval(poll, 5000);
        document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
    }
})();
