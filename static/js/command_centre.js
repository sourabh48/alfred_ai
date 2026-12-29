// Command Centre and Briefing (owner reference images 2026-12-17). Everything shown comes from ALFRED's own APIs; a part
// that cannot be read says so. Money is never counted up from zero: only counts and percentages animate.
(() => {
    const $ = id => document.getElementById(id);
    const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
    const visible = fn => () => { if (!document.hidden) fn(); };

    // The offline voice reads the briefing; the button shows only when Piper is installed on this PC.
    // Home asks for the words when the button is pressed, so opening Home never waits for them; the Briefing page has them.
    const read = $("homeBriefingRead"), source = $("homeBriefingText");
    if (read && window.AlfredVoice) {
        const text = source && JSON.parse(source.textContent);
        AlfredVoice.status().then(state => { read.hidden = !state.speak || text === ""; }).catch(() => {});
        let reading = false;
        read.addEventListener("click", async () => {
            if (reading) { AlfredVoice.stopSpeaking(); return; }
            reading = true; read.textContent = "Stop reading";
            $("homeBriefingStatus").textContent = "";
            try { await AlfredVoice.speak(text ?? (await Alfred.fetchJSON("/api/ai/briefing/")).text); } catch (error) { $("homeBriefingStatus").textContent = error.message; }
            reading = false; read.textContent = "Read my briefing";
        });
    }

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

    let layout = {order: [], hidden: []};  // set by Customise below

    // Home's blocks (owner 2026-12-23): each has its own version. When something changes, only the blocks that differ come
    // back, and only the nodes inside them that differ are replaced, so focus, scroll, open sections, ticked steps and typed
    // text stay. A block that cannot be read says so and leaves the others alone.
    const KEEP = ["open", "data-term-checked"], OURS = ".alfred-btn-icon, .term-tip, .chart-table";  // added in the page, not by the server
    const ease = (element, frames, duration) => { if (!calm()) element.animate(frames, {duration, easing: "ease-out"}); };
    function morph(have, want) {
        for (const {name, value} of want.attributes) if (!KEEP.includes(name) && have.getAttribute(name) !== value) have.setAttribute(name, value);
        for (const {name} of [...have.attributes]) if (!KEEP.includes(name) && !want.hasAttribute(name)) have.removeAttribute(name);
        if (!have.hasAttribute("data-keep")) morphChildren(have, want);
    }
    function morphChildren(have, want) {
        const real = node => !(node.nodeType === 1 && node.matches(OURS)) && node.nodeType !== 8 && !(node.nodeType === 3 && !node.data.trim());
        const wanted = [...want.childNodes].filter(real), keys = new Set(wanted.map(node => node.dataset?.key).filter(Boolean)), listed = have.childElementCount > 0;
        const old = [...have.childNodes].filter(real).filter(node => !node.dataset?.key || keys.has(node.dataset.key) || node.remove());
        const next = node => { do node = node?.nextSibling; while (node && !old.includes(node)); return node ?? null; };
        const used = new Set();
        let place = old[0] ?? null;
        for (const node of wanted) {
            const match = old.find(item => !used.has(item) && (node.dataset?.key ? item.dataset?.key === node.dataset.key : !item.dataset?.key && item.nodeName === node.nodeName));
            if (!match) {
                have.insertBefore(node, place);
                if (listed && node.dataset?.key) ease(node, [{opacity: 0, transform: "translateY(-6px)"}, {opacity: 1, transform: "none"}], 260);
                continue;
            }
            used.add(match);
            if (match === place) place = next(place); else have.insertBefore(match, place);
            if (match.nodeType === 1) morph(match, node);
            else if (match.data.trim() !== node.data.trim()) {
                match.data = node.data;
                if (have.matches("strong, dd, [data-inr], .cc-stat-value")) ease(have, [{opacity: .35}, {opacity: 1}], 400);  // the figure itself is exact at once
            }
        }
        old.filter(node => !used.has(node)).forEach(node => node.remove());
    }
    // The server sends plain numbers; the page writes them as rupees and draws the small trend lines, before comparing.
    const dress = root => {
        root.querySelectorAll("[data-inr]").forEach(node => { node.textContent = Alfred.formatCurrency(node.dataset.inr); });
        const trends = JSON.parse(root.querySelector("#homeTrendData")?.textContent || "null");
        root.querySelectorAll("[data-home-trend]").forEach(place => { const trend = trends[Number(place.dataset.homeTrend)]; place.innerHTML = Alfred.trendRow(trend, trend.name); });
        return root;
    };
    let moneyChart = null, near = null;
    const drawMoney = () => {
        const money = JSON.parse($("homeMoneyData")?.textContent || "null"), canvas = $("homeMoneyChart");
        if (!money || !canvas) { moneyChart?.destroy(); moneyChart = null; return; }
        if (!window.Chart) { if (near !== canvas) { near = canvas; Alfred.whenNear(canvas, drawMoney); } return; }
        moneyChart = Alfred.renderChart(moneyChart, canvas, {type: "line", data: {labels: money.labels, datasets: [
            {label: "Income", data: money.income, fill: true}, {label: "Money out", data: money.outflow, fill: true}]},
            options: {responsive: true, maintainAspectRatio: false}});
    };
    const waiting = () => document.dispatchEvent(new CustomEvent("alfred:reviews", {detail: {waiting: document.querySelectorAll('#homeToday [data-group="ok"]').length}}));
    const blocks = Object.fromEntries([...document.querySelectorAll("[data-block]")].map(node => [node.dataset.block, node]));
    const show = (name, block) => {
        const node = blocks[name], note = node.parentElement.querySelector(".home-block-error"), section = node.closest("[data-empty], .home-setup");
        note.hidden = !block.error;
        note.textContent = block.error ? block.error + (node.childElementCount ? " The last reading is shown." : "") : "";
        if (block.error) return;
        const fresh = document.createElement("template"), focus = document.activeElement;
        fresh.innerHTML = block.html;
        morphChildren(node, dress(fresh.content));
        node.dataset.version = block.version;
        if (focus !== document.activeElement && focus?.isConnected) focus.focus({preventScroll: true});
        if (section) { section.toggleAttribute("data-empty", !block.html); section.hidden = !block.html || layout.hidden.includes(section.id); }
        if (name === "money") drawMoney();
        if (name === "today") waiting();
    };
    let checkedAt = Date.now();
    const refresh = async () => {
        checkedAt = Date.now();
        const versions = new URLSearchParams(Object.entries(blocks).map(([name, node]) => [name, node.dataset.version || "none"]));
        const data = await Alfred.fetchJSON(`/api/home/blocks/?${versions}`);
        // A block that recovered with the same content is not sent again, so its old message goes here.
        Object.entries(blocks).forEach(([name, node]) => { if (data.blocks[name]) show(name, data.blocks[name]); else node.parentElement.querySelector(".home-block-error").hidden = true; });
    };
    if (blocks.today) {
        dress(document.querySelector("main"));
        document.addEventListener("DOMContentLoaded", () => {  // after workspace.js has set the chart look
            drawMoney(); waiting();
            Alfred.enableLiveRefresh("home-blocks", refresh, {intervalMs: 3000, rootId: "homeStatus"});
        });
        document.addEventListener("alfred:reviewed", () => refresh().catch(() => {}));
        // A new day, a background job or a new review changes Home without a saved record, so it also looks every five minutes.
        const look = visible(() => { if (Date.now() - checkedAt > 290000) refresh().catch(() => {}); });
        setInterval(look, 60000);
        document.addEventListener("visibilitychange", look);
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
        const readWeather = () => Alfred.fetchJSON("/api/ai/digest/?part=weather").then(({weather: w}) => {
            if (w?.ok) { latest = w; drawWeather(); }
            document.dispatchEvent(new CustomEvent("alfred:weather", {detail: w}));  // the wall display says why there is none
        }).catch(() => {});
        readWeather();
        setInterval(drawWeather, 60000);
        setInterval(() => { if (!document.hidden) readWeather(); }, 3600000);
    }

    // Mail: unread mail sorted on this PC by plain rules (ASSIST2-019); subjects stay on the page, nothing is stored.
    const mailPost = body => Alfred.fetchJSON("/api/settings/mailbox/", {method: "POST", body: JSON.stringify(body)});
    const BUCKETS = [["needs_reply", "Need a reply"], ["bills", "Bills"], ["newsletters", "Newsletters"], ["other", "Other"]];
    const unread = {};
    const readMail = () => document.querySelectorAll("[data-mail-provider]").forEach(box => {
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
            unread[provider] = inbox.summary.unread;
            const badge = $("homeMailUnread"); badge.textContent = `${Object.values(unread).reduce((sum, count) => sum + count, 0)} unread`; badge.hidden = false;
        }).catch(error => {
            box.replaceChildren(Object.assign(document.createElement("p"), {className: "cc-empty", textContent: error.message}));
        }).finally(() => box.setAttribute("aria-busy", "false"));
    });
    readMail(); setInterval(visible(readMail), 600000);

    // Today's Outlook events under the list, at their own times (read-only Calendars.Read).
    const calendar = $("homeCalendarStatus");
    if (calendar) {
        mailPost({action: "calendar"}).then(({calendar: events}) => {
            const today = new Date(), key = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
            const todays = events.filter(e => e.start.startsWith(key));
            $("homeCalendarEvents").replaceChildren(...todays.map(e => {
                const row = document.createElement("li"), title = document.createElement("strong"), when = document.createElement("span");
                when.textContent = e.all_day ? "All day" : e.start.slice(11, 16); title.textContent = e.subject || "(no title)";
                row.append(when, title);
                if (e.location) row.append(Object.assign(document.createElement("small"), {textContent: e.location}));
                return row;
            }));
            calendar.textContent = todays.length ? `${todays.length} event${todays.length > 1 ? "s" : ""} today.` : "No events today.";
        }).catch(error => { calendar.textContent = error.message; });
    }

    // Customise (owner brief 2026-12-17): which blocks show and in what order, saved on this PC only. The page's own order
    // is the default; the wall display uses the same picker with its own key. A layout saved for the older, smaller cards is carried over: a block takes the place of the first of its
    // cards, and is hidden only if every card it replaced was hidden.
    const grid = $("homeBlocks"), dialog = $("homeLayoutDialog"), list = $("homeLayoutList");
    const CAME_FROM = {homeToday: ["homeFocus", "homeAttention", "homeReminders", "homeComingUp", "homeBriefing"], homeMoney: ["homeNoticed", "homeMoneyLink"]};
    if (grid && dialog && list) {
        const KEY = grid.dataset.layoutKey || "alfred.home.layout", OLD = grid.dataset.layoutKey ? "" : "alfred.cc.layout";
        const cards = [...grid.children].filter(card => card.id);
        const defaults = cards.map(card => card.id);
        const label = card => card.dataset.layoutLabel || card.querySelector("h2")?.textContent.trim().replace(/:.*$/, "") || card.id;
        layout = {order: defaults, hidden: []};
        try {
            let saved = JSON.parse(localStorage.getItem(KEY) || "null");
            const old = saved ? null : JSON.parse(localStorage.getItem(OLD) || "null");
            if (Array.isArray(old?.order) && Array.isArray(old?.hidden)) {
                const now = id => Object.keys(CAME_FROM).find(name => CAME_FROM[name].includes(id)) || id;
                saved = {order: [...new Set(old.order.map(now))], hidden: old.hidden.map(now).filter((id, _, all) => !CAME_FROM[id] || id === "homeToday" && all.filter(other => other === id).length === CAME_FROM[id].length)};
            }
            if (saved && Array.isArray(saved.order) && Array.isArray(saved.hidden)) {
                const known = saved.order.filter(id => defaults.includes(id));
                defaults.forEach((id, index) => { if (!known.includes(id)) known.splice(Math.min(index, known.length), 0, id); });
                layout = {order: known, hidden: saved.hidden.filter(id => defaults.includes(id))};
            }
        } catch (_) { /* The default layout stays. */ }
        const apply = () => {
            layout.order.forEach(id => grid.appendChild($(id)));
            cards.forEach(card => { card.hidden = layout.hidden.includes(card.id) || card.hasAttribute("data-empty"); });
        };
        const save = () => { try { localStorage.setItem(KEY, JSON.stringify(layout)); } catch (_) { /* Applies until the page closes. */ } };
        const announce = text => { $("homeLayoutStatus").textContent = text; };
        const render = focusId => {
            list.replaceChildren(...layout.order.filter(id => !$(id).hasAttribute("data-empty")).map((id, index) => {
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
            try { localStorage.removeItem(KEY); localStorage.removeItem(OLD); } catch (_) { /* Nothing saved. */ }
            render(); announce("Default layout restored.");
        });
    }
    // The local AI engine's state and the newest conversations. The full meters are on the Automations page.
    const chats = $("homeChats");
    if (chats) {
        const when = iso => {
            const at = new Date(iso), today = new Date().toDateString() === at.toDateString();
            return today ? at.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", hourCycle: "h23"}) : at.toLocaleDateString([], {day: "numeric", month: "short"});
        };
        const say = (id, text) => Alfred.setTextIfChanged(id, text);
        const showChats = rows => {
            const empty = text => `<li class="hud-empty">${text}</li>`, e = Alfred.escapeHtml;
            Alfred.setHTML(chats, !rows ? empty("Chat history is off or could not be read.") : rows.map(row =>
                `<li><a href="/ai/insights/#chat=${encodeURIComponent(row.id)}">${e(row.title)}</a><time datetime="${e(row.at)}">${e(when(row.at))}</time></li>`).join("") || empty("No saved conversations yet."));
            chats.setAttribute("aria-busy", "false");
        };
        let chatsAt = 0, busy = false;
        const poll = async () => {
            if (document.hidden || busy) return;
            busy = true;
            const withChats = Date.now() - chatsAt > 60000;
            try {
                const {pc, chats: rows} = await Alfred.fetchJSON(`/api/home/hud/?pc=engine${withChats ? "&chats=1" : ""}`);
                const memory = pc.loaded.includes(pc.model) ? "in memory" : "not in memory now; it loads when you ask";
                say("homeEngine", pc.engine ? `Main model: ${pc.model}, ${memory}` : `Main model: ${pc.model}, unavailable while the engine is down`);
                say("homeEngineLine", pc.engine ? "Local AI: online" : "Local AI: not answering");
                $("homeEngineLine").classList.toggle("is-problem", !pc.engine);
                $("hudDiagnose").hidden = pc.engine;
                document.dispatchEvent(new CustomEvent("alfred:engine", {detail: {online: pc.engine}}));
                if (withChats) { chatsAt = Date.now(); showChats(rows); }
            } catch (error) {  // an old reading is not left standing as if it were current
                say("homeEngine", "The local AI engine's state is unknown."); say("homeEngineLine", "Local AI: unknown");
                if (chats.getAttribute("aria-busy") === "true") showChats(null);
            } finally { busy = false; }
        };
        poll(); setInterval(poll, 15000);
        document.addEventListener("visibilitychange", poll);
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
