// Command Centre and Briefing (owner reference images 2026-12-17). Everything shown comes from ALFRED's own APIs; a part
// that cannot be read says so. Money is never counted up from zero: only counts and percentages animate.
(() => {
    const $ = id => document.getElementById(id);
    const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

    // The offline voice reads the briefing; the button shows only when Piper is installed on this PC.
    const read = $("homeBriefingRead"), source = $("homeBriefingText");
    if (read && source && window.AlfredVoice) {
        const text = JSON.parse(source.textContent);
        AlfredVoice.status().then(state => { read.hidden = !state.speak || !text; }).catch(() => {});
        let reading = false;
        read.addEventListener("click", async () => {
            if (reading) { AlfredVoice.stopSpeaking(); return; }
            reading = true; read.textContent = "Stop reading";
            $("homeBriefingStatus").textContent = "";
            try { await AlfredVoice.speak(text); } catch (error) { $("homeBriefingStatus").textContent = error.message; }
            reading = false; read.textContent = "Read my briefing";
        });
    }

    // Counts and percentages rise to their value once; the real number is in the page from the start.
    document.querySelectorAll("[data-count]").forEach(element => {
        const target = Number(element.dataset.count);
        if (!Number.isFinite(target) || target <= 0 || calm()) return;
        const start = performance.now(), duration = 600;
        const step = now => {
            const t = Math.min((now - start) / duration, 1);
            element.textContent = String(Math.round(target * (1 - (1 - t) ** 3)));
            if (t < 1) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
    });

    // Ask box: the question opens in Ask ALFRED filled in (APP2-012's #ask=), never sent from here.
    const ask = $("homeAsk");
    ask?.addEventListener("submit", event => {
        event.preventDefault();
        const question = $("homeAskInput").value.trim();
        location.href = "/ai/insights/" + (question ? "#ask=" + encodeURIComponent(question.slice(0, 1024)) : "");
    });

    // A suggested question only fills the box in; the arrow opens it in Ask ALFRED.
    document.querySelectorAll("[data-home-question]").forEach(button => button.addEventListener("click", () => {
        $("homeAskInput").value = button.textContent.trim(); $("homeAskInput").focus();
    }));

    // Money panel: the server's figures as a chart and small trend lines; nothing is worked out here.
    const json = id => JSON.parse($(id)?.textContent || "null");
    document.querySelectorAll("[data-home-trend]").forEach(place => {
        const trend = json("homeTrendData")[Number(place.dataset.homeTrend)];
        place.innerHTML = Alfred.trendRow(trend, trend.name);
    });
    const money = json("homeMoneyData");
    if (money && $("homeMoneyChart")) document.addEventListener("DOMContentLoaded", () => {  // after workspace.js has set the chart look
        Alfred.renderChart(null, $("homeMoneyChart"), {type: "line", data: {labels: money.labels, datasets: [
            {label: "Income", data: money.income, fill: true}, {label: "Money out", data: money.outflow, fill: true}]},
            options: {responsive: true, maintainAspectRatio: false}});
    });

    // What ALFRED noticed: one note at a time, chosen with the dots; without this script every note is listed.
    const notes = [...document.querySelectorAll("#homeNoticedList > li")], pager = $("homeNoticedPager");
    if (pager && notes.length > 1) {
        const pick = chosen => {
            notes.forEach((note, index) => { note.hidden = index !== chosen; });
            [...pager.children].forEach((dot, index) => dot.setAttribute("aria-pressed", String(index === chosen)));
            $("homeNoticedCount").textContent = `${chosen + 1} of ${notes.length}`;
        };
        pager.append(...notes.map((note, index) => {
            const dot = document.createElement("button");
            dot.type = "button"; dot.className = "home-dot"; dot.dataset.noIcon = "";
            dot.setAttribute("aria-label", `Note ${index + 1}: ${note.querySelector("strong").textContent}`);
            dot.addEventListener("click", () => pick(index));
            return dot;
        }));
        $("homeNoticedList").setAttribute("aria-live", "polite");
        pager.hidden = false; pick(0);
    }

    // Hero weather (owner 2026-12-22): today's high, low, humidity and condition, and a banner sky that follows them. Night
    // starts at the city's own sunset, so the sky changes while Home stays open. Only the city name leaves this PC (the
    // person's own Google key); when it cannot be read, the usual banner stays and no weather is shown.
    const weather = $("homeWeather"), hero = $("homeHero");
    if (weather && hero) {
        const ICONS = {clear: ["sun", "moon"], partly: ["cloud-sun", "cloud-moon"], cloudy: ["cloud", "cloud"], rain: ["cloud-showers-heavy", "cloud-moon-rain"],
            thunder: ["cloud-bolt", "cloud-bolt"], snow: ["snowflake", "snowflake"], fog: ["smog", "smog"]};
        let latest = null, drawn = "";
        const isDay = w => {
            const now = Date.now(), up = Date.parse(w.sunrise), down = Date.parse(w.sunset), hour = new Date().getHours();
            return up && down ? now >= up && now < down : hour >= 6 && hour < 18;
        };
        const drawWeather = () => {
            if (!latest) return;
            const w = latest, day = isDay(w), part = day ? w.day : w.night, key = JSON.stringify([w, day]);
            if (key === drawn) return;
            drawn = key;
            if (part.sky) { hero.dataset.sky = part.sky; hero.dataset.time = day ? "day" : "night"; }
            const make = (tag, text, className = "") => Object.assign(document.createElement(tag), {textContent: text, className});
            const icon = make("i", "", `fa-solid fa-${(ICONS[part.sky] || ["cloud-sun", "cloud-moon"])[day ? 0 : 1]}`);
            icon.setAttribute("aria-hidden", "true");
            const facts = document.createElement("dl");
            [["High", `${w.high} °C`], ["Low", `${w.low} °C`], ["Humidity", part.humidity == null ? "Unknown" : `${part.humidity}%`], ["Rain", `${w.rain_mm} mm`]].forEach(([name, value]) => {
                const cell = document.createElement("div"); cell.append(make("dt", name), make("dd", value)); facts.append(cell);
            });
            weather.replaceChildren(icon, make("strong", w.city), make("span", `${day ? "Day" : "Night"}${part.label ? `, ${part.label}` : ""}`), facts,
                ...(w.risks.length ? [make("p", `Watch for ${w.risks.join(" and ")}.`)] : []),
                make("small", `${w.source}${w.stale ? ", earlier reading" : ""}. ${w.note}`));
            weather.hidden = false;
        };
        const readWeather = () => Alfred.fetchJSON("/api/ai/digest/?part=weather").then(({weather: w}) => { if (w?.ok) { latest = w; drawWeather(); } }).catch(() => {});
        readWeather();
        setInterval(drawWeather, 60000);
        setInterval(() => { if (!document.hidden) readWeather(); }, 3600000);
    }

    // Mail: unread mail sorted on this PC by plain rules (ASSIST2-019); subjects stay on the page, nothing is stored.
    const mailPost = body => Alfred.fetchJSON("/api/settings/mailbox/", {method: "POST", body: JSON.stringify(body)});
    const BUCKETS = [["needs_reply", "Need a reply"], ["bills", "Bills"], ["newsletters", "Newsletters"], ["other", "Other"]];
    let unread = 0;
    document.querySelectorAll("[data-mail-provider]").forEach(box => {
        const provider = box.dataset.mailProvider, label = box.dataset.mailLabel;
        mailPost({action: "inbox", provider}).then(({inbox}) => {
            const name = Object.assign(document.createElement("p"), {className: "cc-mail-name", textContent: `${label} · ${inbox.summary.unread} unread of the latest ${inbox.summary.total}`});
            const buckets = document.createElement("div"); buckets.className = "cc-mail-buckets";
            BUCKETS.forEach(([key, words]) => {
                const chip = document.createElement("span"); chip.className = "cc-chip";
                chip.textContent = `${words}: ${inbox.summary.buckets[key] || 0}`;
                buckets.append(chip);
            });
            const list = document.createElement("ul"); list.className = "cc-mail-list";
            inbox.messages.filter(m => m.unread).slice(0, 3).forEach(m => {
                const row = document.createElement("li"), who = document.createElement("strong"), what = document.createElement("small");
                who.textContent = m.name || m.from; what.textContent = m.subject || "(no subject)";
                row.append(who, what); list.append(row);
            });
            const pill = document.createElement("p"); pill.className = "cc-pill-note";
            pill.textContent = "Sorted on this PC by your rules; nothing from your mail goes to any AI model.";
            box.replaceChildren(name, buckets, ...(list.children.length ? [list] : []), pill);
            unread += inbox.summary.unread;
            const badge = $("homeMailUnread"); badge.textContent = `${unread} unread`; badge.hidden = false;
        }).catch(error => {
            box.replaceChildren(Object.assign(document.createElement("p"), {className: "cc-empty", textContent: error.message}));
        }).finally(() => box.setAttribute("aria-busy", "false"));
    });

    // Today's Outlook events join the timeline, at their own times (read-only Calendars.Read).
    const calendar = document.querySelector("#homeCalendarStatus[data-outlook]");
    if (calendar) {
        mailPost({action: "calendar"}).then(({calendar: events}) => {
            const today = new Date(), key = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
            const todays = events.filter(e => e.start.startsWith(key));
            const timeline = $("homeTimeline");
            todays.reverse().forEach(e => {
                const slot = document.createElement("li"); slot.className = "cc-slot cc-slot-event";
                const when = Object.assign(document.createElement("span"), {className: "cc-slot-when", textContent: e.all_day ? "All day" : e.start.slice(11, 16)});
                const body = Object.assign(document.createElement("span"), {className: "cc-slot-body"});
                const kind = Object.assign(document.createElement("span"), {className: "cc-slot-kind", textContent: "Outlook"});
                const title = Object.assign(document.createElement("strong"), {textContent: e.subject || "(no title)"});
                body.append(kind, title);
                if (e.location) body.append(Object.assign(document.createElement("small"), {textContent: e.location}));
                slot.append(when, body); timeline.prepend(slot);
            });
            if (todays.length) $("homeTimelineEmpty")?.remove();
            calendar.textContent = todays.length ? `${todays.length} Outlook event${todays.length > 1 ? "s" : ""} today.` : "No Outlook events today.";
        }).catch(error => { calendar.textContent = error.message; });
    }
    // Customise (owner brief 2026-12-17): which cards show and in what order, saved on this PC only. The page's own order
    // is the default; a card added later appears in its default place until moved.
    const grid = document.querySelector(".cc-grid"), dialog = $("homeLayoutDialog"), list = $("homeLayoutList");
    if (grid && dialog && list) {
        const KEY = "alfred.cc.layout";
        const cards = [...grid.children].filter(card => card.id);
        const defaults = cards.map(card => card.id);
        const label = card => card.dataset.layoutLabel || card.querySelector("h2")?.textContent.trim().replace(/:.*$/, "") || card.id;
        let layout = {order: defaults, hidden: []};
        try {
            const saved = JSON.parse(localStorage.getItem(KEY) || "null");
            if (saved && Array.isArray(saved.order) && Array.isArray(saved.hidden)) {
                const known = saved.order.filter(id => defaults.includes(id));
                defaults.forEach((id, index) => { if (!known.includes(id)) known.splice(Math.min(index, known.length), 0, id); });
                layout = {order: known, hidden: saved.hidden.filter(id => defaults.includes(id))};
            }
        } catch (_) { /* The default layout stays. */ }
        const apply = () => {
            layout.order.forEach(id => grid.appendChild($(id)));
            cards.forEach(card => { card.hidden = layout.hidden.includes(card.id); });
        };
        const save = () => { try { localStorage.setItem(KEY, JSON.stringify(layout)); } catch (_) { /* Applies until the page closes. */ } };
        const announce = text => { $("homeLayoutStatus").textContent = text; };
        const render = focusId => {
            list.replaceChildren(...layout.order.map((id, index) => {
                const card = $(id), name = label(card), item = document.createElement("li");
                item.className = "cc-layout-item";
                const box = document.createElement("input");
                box.type = "checkbox"; box.className = "form-check-input"; box.id = `layout-${id}`; box.checked = !layout.hidden.includes(id);
                box.addEventListener("change", () => {
                    layout.hidden = box.checked ? layout.hidden.filter(h => h !== id) : [...layout.hidden, id];
                    apply(); save(); announce(`${name} ${box.checked ? "shown" : "hidden"}.`);
                });
                const text = document.createElement("label");
                text.htmlFor = box.id; text.textContent = name;
                item.append(box, text);
                [["up", -1, "arrow-up"], ["down", 1, "arrow-down"]].forEach(([word, step, icon]) => {
                    const button = document.createElement("button");
                    button.type = "button"; button.className = "cc-layout-move"; button.dataset.noIcon = "";
                    button.setAttribute("aria-label", `Move ${name} ${word}`);
                    button.innerHTML = `<i class="fa-solid fa-${icon}" aria-hidden="true"></i>`;
                    button.disabled = index + step < 0 || index + step >= layout.order.length;
                    button.addEventListener("click", () => {
                        const order = [...layout.order];
                        [order[index], order[index + step]] = [order[index + step], order[index]];
                        layout.order = order; apply(); save(); render(`${id}:${word}`);
                        announce(`${name} moved to position ${index + step + 1} of ${order.length}.`);
                    });
                    button.dataset.focusKey = `${id}:${word}`;
                    item.append(button);
                });
                return item;
            }));
            if (focusId) {
                const again = list.querySelector(`[data-focus-key="${focusId}"]`);
                (again && !again.disabled ? again : list.querySelector(`[data-focus-key^="${focusId.split(":")[0]}:"]:not(:disabled)`))?.focus();
            }
        };
        apply();
        $("homeCustomise")?.addEventListener("click", () => { render(); dialog.showModal(); });
        $("homeLayoutReset")?.addEventListener("click", () => {
            layout = {order: defaults, hidden: []}; apply();
            try { localStorage.removeItem(KEY); } catch (_) { /* Nothing saved. */ }
            render(); announce("Default layout restored.");
        });
    }
    // Pack the cards: each takes only the rows its own height needs, in the same reading order as before.
    if (grid && window.ResizeObserver) {
        const pack = card => { card.style.gridRowEnd = `span ${Math.ceil(card.offsetHeight) + 16}`; };
        const watcher = new ResizeObserver(entries => entries.forEach(entry => { if (!entry.target.hidden) pack(entry.target); }));
        grid.classList.add("is-packed");
        [...grid.children].forEach(card => { pack(card); watcher.observe(card, {box: "border-box"}); });
    }

    // HUD (owner briefs 2026-12-18 and 2026-12-22). PC meters every 5 s; activity, AI speed and job health every minute;
    // recent conversations once. Only while Home is visible, one request at a time. What cannot be read says Unknown.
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
            const line = pc.engine ? `Main model: ${pc.model}, ${pc.loaded.includes(pc.model) ? "in memory" : "not in memory now; it loads when you ask"}`
                : `Main model: ${pc.model}, unavailable while the engine is down`;
            if ($("homeEngine").textContent !== line) $("homeEngine").textContent = line;
            document.dispatchEvent(new CustomEvent("alfred:engine", {detail: {online: pc.engine}}));
        };
        const showAI = ai => {
            put("first", ai.first_answer_s == null ? "Not measured yet" : `${ai.first_answer_s} s`);
            put("speed", ai.words_speed == null ? "Not measured yet" : `${ai.words_speed} tokens a second`);
            put("jobs", ai.jobs_never === ai.jobs ? "None has run yet" : `${ai.jobs_ok} of ${ai.jobs}${ai.jobs_missed ? `, ${ai.jobs_missed} missed` : ""}${ai.jobs_failed ? `, ${ai.jobs_failed} failed` : ""}`, null, ai.jobs_missed || ai.jobs_failed ? "mid" : "");
        };
        const chats = $("homeChats");
        const showChats = rows => {
            const say = text => Object.assign(document.createElement("li"), {className: "hud-empty", textContent: text});
            chats.replaceChildren(...(!rows ? [say("Chat history is off or could not be read.")] : rows.length ? rows.map(row => {
                const item = document.createElement("li"), link = document.createElement("a"), time = document.createElement("time");
                link.href = `/ai/insights/#chat=${encodeURIComponent(row.id)}`; link.textContent = row.title;
                time.dateTime = row.at; time.textContent = when(row.at);
                item.append(link, time);
                return item;
            }) : [say("No saved conversations yet.")]));
            chats.setAttribute("aria-busy", "false");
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
        let activityAt = 0, chatsDone = false, busy = false;
        const poll = async () => {
            if (document.hidden || busy) return;
            busy = true;
            const parts = new URLSearchParams();
            if (Date.now() - activityAt > 60000) parts.set("activity", "1");
            if (!chatsDone) parts.set("chats", "1");
            try {
                const data = await Alfred.fetchJSON(`/api/home/hud/${parts.size ? `?${parts}` : ""}`);
                showPC(data.pc);
                $("hudMetersNote").textContent = "Read from this PC every few seconds while Home is open.";
                if (data.activity) { activityAt = Date.now(); showActivity(data.activity); showAI(data.ai); }
                if ("chats" in data) { chatsDone = true; showChats(data.chats); }
            } catch (error) {  // old readings are not left standing as if they were current
                meters.querySelectorAll("[data-meter]").forEach(row => put(row.dataset.meter, null));
                $("hudMetersNote").textContent = "This PC's figures could not be read just now. ALFRED tries again every few seconds.";
                $("homeEngine").textContent = "The local AI engine's state is unknown.";
                if (log.getAttribute("aria-busy") === "true") {
                    log.replaceChildren(Object.assign(document.createElement("li"), {className: "hud-empty", textContent: "Activity could not be read just now."}));
                    showChats(null);
                }
            } finally { busy = false; }
        };
        poll(); setInterval(poll, 5000);
        document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
        const clock = $("hudClock");
        setInterval(() => { clock.textContent = new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", hourCycle: "h23"}); }, 15000);
    }

    // Command bar: Speak fills the question in (never asks it); the Hey ALFRED switch is the same one as in Settings.
    const speakButton = $("hudSpeak"), wakeButton = $("hudWake"), note = $("hudCommandNote");
    if (speakButton && window.AlfredVoice) {
        const wakeOn = () => { try { return localStorage.getItem("alfred.wakeWord") === "on"; } catch { return false; } };
        AlfredVoice.status().then(voice => {
            speakButton.hidden = !voice.listen;
            wakeButton.hidden = !voice.wake;
            wakeButton.setAttribute("aria-pressed", String(wakeOn()));
        }).catch(() => {});
        speakButton.addEventListener("click", async () => {
            if (AlfredVoice.listening) { AlfredVoice.stop(); return; }
            speakButton.setAttribute("aria-pressed", "true"); speakButton.querySelector("span").textContent = "Stop";
            try {
                const text = await AlfredVoice.listen(stage => {
                    note.textContent = stage === "listening" ? "Listening. Pause or press Stop when you finish." : "Turning your speech into text on this PC.";
                });
                if (text) $("homeAskInput").value = text;
                note.textContent = text ? "Check the text, then press the arrow to open it in Ask ALFRED. Nothing has been asked yet." : "No speech was heard.";
            } catch (error) {
                note.textContent = error.name === "NotAllowedError" ? "Microphone access was not allowed." : error.message;
            } finally { speakButton.setAttribute("aria-pressed", "false"); speakButton.querySelector("span").textContent = "Speak"; }
        });
        wakeButton.addEventListener("click", () => {
            const on = !wakeOn();
            try { localStorage.setItem("alfred.wakeWord", on ? "on" : "off"); localStorage.removeItem("alfred.wakeWord.muted"); } catch {}
            document.dispatchEvent(new CustomEvent("alfred:wake-word"));
            wakeButton.setAttribute("aria-pressed", String(on));
            note.textContent = on ? 'Hey ALFRED is on for this PC: say it, then your question.' : "Hey ALFRED is off.";
        });
    }
})();
