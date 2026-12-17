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

    // Hero weather: only the city name leaves this PC (the person's own Google key); hidden when it cannot be read.
    const weather = $("homeWeather");
    if (weather) {
        Alfred.fetchJSON("/api/ai/digest/?part=weather").then(data => {
            const w = data.weather;
            if (!w || !w.ok) return;
            const icon = document.createElement("i");
            icon.className = "fa-solid fa-cloud-sun"; icon.setAttribute("aria-hidden", "true");
            const text = document.createElement("span"); text.textContent = w.text.replace(/ Watch for:.*$/, "");
            const note = document.createElement("small"); note.textContent = `${w.source}${w.stale ? ", earlier reading" : ""}. ${w.note}`;
            weather.replaceChildren(icon, text, note); weather.hidden = false;
        }).catch(() => {});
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
})();
