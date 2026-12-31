// Wall display (ALFRED 3.0 L3-DISPLAY, L3-WIDGET). The server leaves private words out unless this page asks for them after a
// tap; they stay for the stated time, then the guest reading is drawn again. command_centre.js draws the weather and the
// Customise list. Nothing from a record is kept in this browser, only the layout and the night hours.
(() => {
    const $ = id => document.getElementById(id), wall = $("wall"), e = Alfred.escapeHtml;
    const cards = [...document.querySelectorAll("[data-part]")], SLOW = ["holidays", "briefing", "family"];  // these may ask Google
    const KEY = "alfred.wall", CHECK_MS = 15000, REREAD_MS = 290000;
    let options = {name: "", weather: true, photos: true, from: "22:00", to: "06:00"};
    try { options = {...options, ...JSON.parse(localStorage.getItem(KEY) || "{}")}; } catch (_) { /* The defaults stay. */ }
    let guest = {}, until = 0, turn = 0, signedOut = false, silentSince = null;
    let day = "", touchedAt = Date.now(), checkedAt = Date.now(), readAt = Date.now(), dimmed = null, focused = null;
    const showing = () => Date.now() < until;
    const say = text => { $("wallSaid").textContent = text; };
    const clock = at => at.toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
    const dayName = iso => new Date(`${iso}T00:00`).toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"});

    // ---- Widgets
    const empty = text => `<p class="cc-empty">${e(text)}</p>`;
    const row = (text, why, tone = "") => `<li${tone ? ` data-tone="${e(tone)}"` : ""}><strong>${e(text)}</strong>${why ? `<span>${e(why)}</span>` : ""}</li>`;
    const rows = (items, more = 0, hidden = 0) => (items.length ? `<ul class="wall-list">${items.join("")}</ul>` : "")
        + (more ? `<p class="wall-more">and ${more} more</p>` : "")
        + (hidden ? `<p class="wall-more"><i class="fa-solid fa-lock" aria-hidden="true"></i> ${hidden} private item${hidden > 1 ? "s" : ""}</p>` : "");
    const listed = (part, none) => part.rows.length || part.private ? rows(part.rows.map(item => row(item.text, item.why, item.tone)), part.more, part.private) : empty(none);
    const DRAW = {
        today: part => listed(part, "Nothing needs you right now."),
        soon: part => listed(part, "Nothing is coming up."),
        alarms: part => part.rows.length ? rows(part.rows.map(item => item.timer
            ? `<li><strong>${e(item.text)}</strong><span class="wall-timer" data-ends="${e(item.at)}" data-then="${e(item.why)}"></span></li>` : row(item.text, item.why)), part.more) : empty("No alarms or timers set."),
        trip: ({trip}) => trip ? `<p class="wall-big">${trip.days > 1 ? `${trip.days} days` : trip.days ? "Tomorrow" : "Today"}</p><p class="wall-place">${e(trip.place)}</p><p class="wall-more">${e(dayName(trip.on))}</p>` : empty("No trip planned."),
        lists: ({lists}) => lists.map(list => `<h3>${e(list.label)}</h3>` + (list.items.length ? rows(list.items.map(text => row(text)), list.count - list.items.length)
            : `<p class="wall-more">${list.count ? `${list.count} thing${list.count > 1 ? "s" : ""} on the list` : "Nothing on the list"}</p>`)).join(""),
        holidays: part => part.rows.length ? rows(part.rows.map(item => row(item.text, dayName(item.on)))) + `<p class="wall-source">${e(part.source)}</p>` : empty("No holidays listed."),
        family: part => (part.rows.length ? rows(part.rows.map(item => row(item.text, `${dayName(item.on)}, ${item.when}`)), part.more) : empty("No family events in the next 7 days."))
            + (part.problem ? `<p class="wall-more">Some calendars could not be read. The Family page says which.</p>` : ""),
        briefing: ({lines}) => !lines ? empty("Your briefing is private. Show details to read it.") : lines.length ? rows(lines.map(line => row(line.text, line.section))) : empty("Nothing to report today."),
    };
    function draw(parts) {
        cards.forEach(card => {
            const part = parts[card.dataset.part], body = card.querySelector(".wall-body");
            if (!part) return;
            Alfred.setHTMLIfChanged(body, part.error ? empty(part.error) : DRAW[card.dataset.part](part));
            body.setAttribute("aria-busy", "false");
        });
        timers();
    }
    // The one line of the resting view. Always from the guest reading.
    function next() {
        const away = item => new Date(item.at) - Date.now();
        const soon = guest.alarms?.rows?.find(item => away(item) > -60000 && away(item) < 86400000), today = guest.today, trip = guest.trip?.trip;
        const first = today?.rows?.[0];
        return soon ? `${soon.text}: ${soon.timer ? clock(new Date(soon.at)) : soon.why}` : first ? `${first.text}${first.why ? `: ${first.why}` : ""}`
            : today?.private ? `${today.private} private item${today.private > 1 ? "s" : ""} for today`
            : trip ? `${trip.place}: ${trip.days > 1 ? `in ${trip.days} days` : trip.days ? "tomorrow" : "today"}` : "";
    }
    function timers() {
        document.querySelectorAll("[data-ends]").forEach(node => {
            const left = Math.round((new Date(node.dataset.ends) - Date.now()) / 1000), two = value => String(value).padStart(2, "0");
            const hours = Math.floor(left / 3600), minutes = Math.floor(left / 60) % 60;
            node.textContent = left > 0 ? `${hours ? `${hours}:${two(minutes)}` : minutes}:${two(left % 60)} left` : node.dataset.then;
        });
    }

    // ---- Photo frame: only in the resting view, only pictures the server lists now. One that leaves the list leaves the screen.
    let photos = [], photo = "", photoAt = 0;
    const framing = () => options.photos && !signedOut && !dimmed && wall.dataset.view === "rest";
    function clearPhoto() { photo = ""; $("wallPhoto").hidden = true; $("wallPhoto").removeAttribute("src"); wall.removeAttribute("data-photo"); }
    function nextPhoto() {
        photoAt = Date.now();
        const at = photos.indexOf(photo), name = photos.length ? photos[at < 0 ? Math.floor(Math.random() * photos.length) : (at + 1) % photos.length] : "";
        if (!name) return clearPhoto();
        if (name === photo) return;
        const coming = Object.assign(new Image(), {id: "wallPhoto", className: "wall-photo", alt: ""});
        coming.onload = () => {
            if (!framing() || !photos.includes(name)) return;
            photo = name; $("wallPhoto").replaceWith(coming); wall.dataset.photo = "";
        };
        coming.onerror = () => { photos = photos.filter(item => item !== name); if (name === photo) clearPhoto(); };
        coming.src = `/display/photo/${encodeURIComponent(name)}/`;
    }
    function setPhotos(part) {
        photos = part?.photos || [];
        if (photo && !photos.includes(photo)) { clearPhoto(); nextPhoto(); }
        else if (framing() && !photo) nextPhoto();
    }

    // ---- An announcement for this display: shown for two minutes or until OK, and read aloud outside the night hours.
    const box = $("wallSay");
    let lastSaid = "", closing = null;
    function announce(said) {
        if (!said || said.id === lastSaid) return;
        lastSaid = said.id; $("wallSayText").textContent = said.text;
        $("wallSaySilent").hidden = navigator.userActivation?.hasBeenActive !== false;  // a browser plays no sound before the first touch
        if (!box.open) box.showModal();
        clearTimeout(closing); closing = setTimeout(() => box.close(), 120000);
        if (!dimmed) AlfredVoice.status().then(voice => { if (voice.speak && box.open) return AlfredVoice.speak(said.text); }).catch(() => {});  // the words are on the screen
    }
    box.addEventListener("close", () => { clearTimeout(closing); AlfredVoice.stopSpeaking(); });

    // ---- Reading
    async function read(parts, details) {
        const data = await Alfred.fetchJSON(`/api/display/?parts=${parts.join(",")}${details ? "&details=1" : ""}&name=${encodeURIComponent(options.name)}`);
        if (!data.parts) throw Object.assign(new Error("Sign in again."), {status: 401});  // a sign-in page came back instead
        if (!signedOut) announce(data.announcement);
        return data;
    }
    const ended = error => error.status === 401 || error.status === 403;
    function quiet(error) {
        if (ended(error)) return signOut();
        silentSince ??= new Date();
        privacy();
    }
    async function load() {
        if (signedOut) return;
        const mine = ++turn, details = showing(), wanted = cards.filter(card => !card.hidden).map(card => card.dataset.part).concat(framing() ? "frame" : []);
        readAt = Date.now();
        Object.keys(guest).forEach(name => { if (!wanted.includes(name)) delete guest[name]; });
        await Promise.all([wanted.filter(name => !SLOW.includes(name)), wanted.filter(name => SLOW.includes(name))].filter(parts => parts.length).map(async parts => {
            try {
                const data = await read(parts, details);
                if (mine !== turn || signedOut || (data.details && !showing())) return;  // a newer reading, or the minute is over
                if (!data.details) Object.assign(guest, data.parts);
                silentSince = null;
                if (data.parts.frame) setPhotos(data.parts.frame);
                draw(data.parts); privacy(); $("wallNext").textContent = next();
            } catch (error) {
                quiet(error);
                if (!ended(error)) throw error;  // the live-refresh helper tries again later, less and less often
            }
        }));
    }
    const reload = () => load().catch(() => {});

    // ---- Private details
    function privacy() {
        const left = Math.ceil((until - Date.now()) / 1000);
        wall.toggleAttribute("data-details", showing());
        Alfred.setTextIfChanged($("wallPrivacy"), silentSince ? `ALFRED has not answered since ${clock(silentSince)}` : showing() ? `Private details show for ${left} more second${left === 1 ? "" : "s"}` : "Private details are hidden");
        Alfred.setTextIfChanged($("wallDetails"), showing() ? "Hide details now" : "Show details for 1 minute");
    }
    function hide(spoken = true) {
        if (!until) return;
        until = 0; turn += 1;  // an answer still on its way is dropped
        cards.forEach(card => { if (!guest[card.dataset.part]) card.querySelector(".wall-body").replaceChildren(); });
        draw(guest); privacy();
        if (spoken) { say("Private details are hidden."); reload(); }
    }
    $("wallDetails").addEventListener("click", () => {
        if (showing()) return hide();
        until = Date.now() + Number(wall.dataset.detailsSeconds) * 1000;
        privacy(); reload(); say("Private details show for one minute.");
    });
    addEventListener("pagehide", () => hide(false));

    // ---- Sign-in ended: only the clock stays. Signing in again, here or in another tab, brings the page back.
    function signOut() {
        if (signedOut) return;
        signedOut = true; until = 0; guest = {}; turn += 1; photos = []; clearPhoto();
        Alfred.disableLiveRefresh("wall"); Alfred.disableLiveRefresh("alarm-ring");
        document.querySelectorAll("dialog[open]").forEach(dialog => dialog.close());
        [$("homeBlocks"), $("homeWeather"), $("wallNoWeather"), $("wallNext"), $("wallBar")].forEach(node => node.remove());
        delete $("homeHero").dataset.sky; delete $("homeHero").dataset.time;
        wall.dataset.ended = ""; $("wallSignIn").hidden = false;
        say("Sign-in has ended. Sign in again.");
    }
    const check = () => read(framing() ? ["frame"] : [], false).then(data => { if (data.parts.frame && !signedOut) setPhotos(data.parts.frame); if (signedOut) location.reload(); else if (silentSince) reload(); }).catch(quiet);

    // ---- Resting view after an idle time; any touch or key wakes it, and that first touch presses nothing.
    const resting = () => wall.dataset.view === "rest";
    function rest() {
        hide(false); focused = document.activeElement;
        wall.dataset.view = "rest"; $("alfredMainScroll").scrollTo(0, 0);
        if (framing()) check();
    }
    function wake() {
        touchedAt = Date.now();
        if (!resting()) return;
        wall.dataset.view = "full"; clearPhoto(); focused?.focus?.({preventScroll: true}); reload();
    }
    document.addEventListener("click", event => {
        if (resting() && !event.target.closest("dialog")) { event.preventDefault(); event.stopPropagation(); }
        wake();
    }, true);
    document.addEventListener("keydown", event => {
        if (resting() && [" ", "Enter"].includes(event.key)) event.preventDefault();
        wake();
    }, true);
    ["pointerup", "pointercancel"].forEach(type => document.addEventListener(type, event => { if (event.pointerType === "touch") setTimeout(wake, 80); }));  // a swipe makes no click
    ["pointermove", "wheel"].forEach(type => document.addEventListener(type, () => { if (!resting()) touchedAt = Date.now(); }, {passive: true}));

    // ---- Night hours, weather switch and full screen
    function night() {
        const now = new Date().toTimeString().slice(0, 5), {from, to} = options;
        const dim = from < to ? now >= from && now < to : from > to && (now >= from || now < to);
        if (dim === dimmed) return;
        if (dim || dimmed) {  // the theme is only touched at the start and the end of the night
            let saved = null;
            try { saved = localStorage.getItem("alfred.appearance"); } catch (_) { /* Follows Windows. */ }
            window.alfredSetTheme?.(dim || (saved ? saved === "dark" : matchMedia("(prefers-color-scheme: dark)").matches));
        }
        dimmed = dim; wall.toggleAttribute("data-night", dim);
        if (dim) clearPhoto();
    }
    const fields = {name: $("wallName"), weather: $("wallWeather"), photos: $("wallPhotos"), from: $("wallNightFrom"), to: $("wallNightTo")};
    function apply() {
        fields.name.value = options.name; fields.weather.checked = options.weather; fields.photos.checked = options.photos; fields.from.value = options.from; fields.to.value = options.to;
        wall.toggleAttribute("data-no-weather", !options.weather);
        night();
    }
    const keep = () => { try { localStorage.setItem(KEY, JSON.stringify(options)); } catch (_) { /* Applies until the page closes. */ } };
    fields.name.addEventListener("change", () => { options.name = fields.name.value.trim(); keep(); });
    ["weather", "photos"].forEach(name => fields[name].addEventListener("change", () => { options[name] = fields[name].checked; apply(); keep(); }));
    ["from", "to"].forEach(name => fields[name].addEventListener("change", () => { if (fields[name].value) { options[name] = fields[name].value; apply(); keep(); } }));
    $("homeLayoutReset").addEventListener("click", () => { options = {name: "", weather: true, photos: true, from: "22:00", to: "06:00"}; apply(); keep(); });
    $("homeLayoutDialog").addEventListener("close", reload);  // a widget that was just switched on has nothing to show yet
    document.addEventListener("alfred:weather", ({detail}) => {
        if (signedOut) return;
        $("wallNoWeather").hidden = detail.ok; $("wallNoWeather").textContent = detail.ok ? "" : detail.text;
    });

    let awake = null;
    const keepAwake = async () => {  // a tablet in full screen stays on; elsewhere its own screen timeout holds
        if (document.fullscreenElement && !document.hidden) awake = await navigator.wakeLock?.request("screen").catch(() => null);
        else { awake?.release(); awake = null; }
    };
    $("wallFull").hidden = !document.fullscreenEnabled;
    $("wallFull").addEventListener("click", () => (document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen()).catch(() => say("Full screen is not allowed here.")));
    document.addEventListener("fullscreenchange", () => {
        const label = $("wallFull")?.querySelector("span");
        if (label) label.textContent = document.fullscreenElement ? "Leave full screen" : "Full screen";
        keepAwake();
    });

    // ---- One tick a second
    function tick() {
        const now = new Date(), today = now.toDateString();
        Alfred.setHTMLIfChanged($("wallClock"), new Intl.DateTimeFormat([], {hour: "numeric", minute: "2-digit"}).formatToParts(now)
            .map(part => part.type === "dayPeriod" ? `<small>${e(part.value)}</small>` : e(part.value)).join(""));
        if (today !== day) {
            $("wallDate").textContent = now.toLocaleDateString([], {weekday: "long", day: "numeric", month: "long"});
            if (day) reload();
            day = today;
        }
        night();
        if (!signedOut) {
            if (until && !showing()) hide();
            privacy(); timers(); $("wallNext").textContent = next();
            if (document.querySelector("dialog[open]")) wake();  // an alarm rings, or Customise is open
            else if (framing() && now - photoAt > Number(wall.dataset.photoSeconds) * 1000) nextPhoto();
            else if (!resting() && now - touchedAt > Number(wall.dataset.idleSeconds) * 1000) rest();
        }
        if (document.hidden) return;
        if (now - checkedAt > CHECK_MS) { checkedAt = +now; check(); }
        // A new day, the household list or a background job changes the page without a saved record, as on Home.
        if (!signedOut && now - readAt > REREAD_MS) reload();
    }
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) return hide(false);
        keepAwake(); checkedAt = Date.now(); check(); tick();
    });
    document.addEventListener("DOMContentLoaded", () => {  // after workspace.js has set the theme
        apply(); tick(); setInterval(tick, 1000); reload();
        Alfred.enableLiveRefresh("wall", load, {intervalMs: 3000, rootId: "wallStatus"});
    });
})();
