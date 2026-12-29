// ALFRED 2.0 shell (owner brief 2026-12-16): page tabs so a long page shows one group at a time, and a Ctrl+K
// command palette over every page, the current page's tabs and sections, and a few quick actions.
(() => {
    const main = document.getElementById("alfredMainScroll");

    // ---- Page tabs: sections marked data-page-tab="Label" become tabs; the rest of the page stays always visible.
    const marked = main ? [...main.querySelectorAll("[data-page-tab]")].filter(e => !e.parentElement.closest("[data-page-tab]")) : [];
    const tabs = [];
    function slug(text) { return text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""); }
    function select(tab, {focus = false, remember = true} = {}) {
        tabs.forEach(t => {
            const on = t === tab;
            t.button.setAttribute("aria-selected", String(on)); t.button.tabIndex = on ? 0 : -1;
            t.panel.hidden = !on;
        });
        if (remember) history.replaceState(history.state, "", `${location.pathname}${location.search}#tab-${tab.id}`);
        if (focus) tab.button.focus();
        const bar = tab.button.parentElement;  // on a phone the chosen tab may sit past the edge of the bar
        bar.scrollLeft = tab.button.offsetLeft - (bar.clientWidth - tab.button.offsetWidth) / 2;
        window.dispatchEvent(new Event("resize"));  // charts drawn while hidden take their real size now
    }
    function tabFor(element) { return tabs.find(t => t.panel.contains(element)); }
    function reveal(element) {
        const tab = element && tabFor(element);
        if (tab && tab.panel.hidden) select(tab);
    }
    if (marked.length) {
        const order = (main.querySelector("[data-page-tabs]")?.dataset.pageTabs || "").split(",").map(s => s.trim()).filter(Boolean);
        const groups = new Map();
        marked.forEach(e => { const label = e.dataset.pageTab; if (!groups.has(label)) groups.set(label, []); groups.get(label).push(e); });
        const labels = [...groups.keys()].sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99));
        const bar = document.createElement("div");
        bar.className = "page-tabs"; bar.setAttribute("role", "tablist"); bar.setAttribute("aria-label", "Parts of this page");
        marked[0].before(bar);
        let anchor = bar;
        labels.forEach(label => {
            const id = slug(label), button = document.createElement("button"), panel = document.createElement("div");
            button.type = "button"; button.id = `page-tab-${id}`; button.setAttribute("role", "tab"); button.textContent = label;
            button.setAttribute("aria-controls", `page-panel-${id}`); button.dataset.noIcon = "";
            panel.id = `page-panel-${id}`; panel.setAttribute("role", "tabpanel"); panel.setAttribute("aria-labelledby", button.id);
            panel.className = "page-tab-panel";
            groups.get(label).forEach(e => panel.append(e));
            anchor.after(panel); anchor = panel;
            bar.append(button);
            const tab = {id, label, button, panel}; tabs.push(tab);
            button.addEventListener("click", () => select(tab));
        });
        bar.addEventListener("keydown", event => {
            const at = tabs.findIndex(t => t.button === document.activeElement);
            const move = {ArrowRight: 1, ArrowLeft: -1, Home: -at, End: tabs.length - 1 - at}[event.key];
            if (at < 0 || move === undefined) return;
            event.preventDefault(); select(tabs[(at + move + tabs.length) % tabs.length], {focus: true});
        });
        function fromHash() {
            const hash = decodeURIComponent(location.hash.slice(1));
            const named = hash.startsWith("tab-") ? tabs.find(t => t.id === hash.slice(4)) : null;
            const target = !named && hash ? document.getElementById(hash) : null;
            const tab = named || (target && tabFor(target)) || tabs.find(t => t.panel.querySelector("[data-page-tab-default]")) || tabs[0];
            select(tab, {remember: false});
            if (target) requestAnimationFrame(() => target.scrollIntoView({block: "start"}));
        }
        fromHash(); window.addEventListener("hashchange", fromHash);
        // Page scripts scroll to or focus a form, result or error that may sit in another tab: open that tab first.
        const scroll = Element.prototype.scrollIntoView, focus = HTMLElement.prototype.focus;
        Element.prototype.scrollIntoView = function (...args) { reveal(this); return scroll.apply(this, args); };
        HTMLElement.prototype.focus = function (...args) { reveal(this); return focus.apply(this, args); };
        main.addEventListener("invalid", event => reveal(event.target), true);  // a form check that fails points at its field
        document.addEventListener("click", event => {  // in-page links to a section in another tab
            const link = event.target.closest?.("a[href^='#'], a[href*='#']");
            if (!link || link.pathname !== location.pathname) return;
            const target = document.getElementById(decodeURIComponent(link.hash.slice(1)));
            if (target) reveal(target);
        });
    }

    // ---- Phones: a table wider than its card turns into one block per row, with each column's name beside its value.
    const phone = matchMedia("(max-width: 767.98px)");
    function stackTables() {
        main.querySelectorAll(".table-responsive > table.table:not(.share-grid, .share-links)").forEach(table => {
            if (!phone.matches) { table.classList.remove("is-stacked"); return; }
            if (!table.offsetParent || !table.tHead) return;
            if (table.scrollWidth > table.parentElement.clientWidth + 4) table.classList.add("is-stacked");
            if (!table.classList.contains("is-stacked")) return;
            const names = [...table.tHead.rows[0].cells].map(cell => cell.innerText.trim());
            for (const body of table.tBodies) for (const row of body.rows) if (row.cells.length === names.length)
                [...row.cells].forEach((cell, index) => { if (names[index]) cell.dataset.label = names[index]; });
        });
    }
    if (main) {
        let waiting = 0;
        const later = () => { cancelAnimationFrame(waiting); waiting = requestAnimationFrame(stackTables); };
        new MutationObserver(() => { if (phone.matches) later(); }).observe(main, {childList: true, subtree: true});
        window.addEventListener("resize", later); later();
    }

    // ---- Sidebar favourites (owner brief 2026-12-22): a star beside each page pins it at the top, on this PC only.
    const FAVOURITES = "alfred.nav.favourites", menu = document.getElementById("sidebarMenu"), pinned = document.getElementById("navFavouritesList");
    const links = menu ? [...menu.querySelectorAll("a.nav-link")] : [];
    let favourites = [];
    try { const saved = JSON.parse(localStorage.getItem(FAVOURITES) || "[]"); if (Array.isArray(saved)) favourites = saved; } catch { /* none kept */ }
    const linkFor = href => links.find(link => link.getAttribute("href") === href);
    favourites = favourites.filter(linkFor);
    function star(href) {
        const on = favourites.includes(href), button = document.createElement("button"), name = linkFor(href).textContent.trim();
        button.type = "button"; button.className = "nav-star"; button.dataset.noIcon = ""; button.dataset.href = href;
        button.setAttribute("aria-pressed", String(on)); button.setAttribute("aria-label", `Favourite: ${name}`);
        button.innerHTML = `<i class="fa-${on ? "solid" : "regular"} fa-star" aria-hidden="true"></i>`;
        return button;
    }
    function drawFavourites() {
        links.forEach(link => { link.parentElement.querySelector(".nav-star")?.remove(); link.after(star(link.getAttribute("href"))); });
        pinned.replaceChildren(...favourites.map(href => {
            const item = document.createElement("li"); item.className = "nav-item";
            item.append(linkFor(href).cloneNode(true), star(href));
            return item;
        }));
        document.getElementById("navFavouritesSection").hidden = !favourites.length;
    }
    function toggleFavourite(href) {
        const on = favourites.includes(href);
        favourites = on ? favourites.filter(item => item !== href) : [...favourites, href];
        try { localStorage.setItem(FAVOURITES, JSON.stringify(favourites)); } catch { /* applies until the page closes */ }
        drawFavourites();
        document.getElementById("navFavouritesStatus").textContent = `${linkFor(href).textContent.trim()} ${on ? "removed from" : "added to"} favourites.`;
    }
    if (pinned) {
        drawFavourites();
        menu.addEventListener("click", event => {
            const button = event.target.closest(".nav-star");
            if (!button) return;
            toggleFavourite(button.dataset.href);
            linkFor(button.dataset.href).parentElement.querySelector(".nav-star").focus({preventScroll: true});
        });
    }

    // ---- Command palette
    const palette = document.getElementById("shellPalette");
    const trigger = document.getElementById("shellSearch");
    if (!palette || !trigger) return;
    const input = palette.querySelector("input"), list = palette.querySelector("ul");
    let items = [], shown = [], active = 0, opener = null;
    function collect() {
        const seen = new Set(), out = [];
        const add = (label, hint, run, key) => { if (!label || seen.has(key || label + hint)) return; seen.add(key || label + hint); out.push({label, hint, run}); };
        document.querySelectorAll("#sidebarMenu a.nav-link").forEach(a => add(a.textContent.trim(), "Page", () => { location.href = a.href; }, a.getAttribute("href")));
        add("Ask ALFRED a question", "Action", () => { location.href = "/ai/insights/"; });
        add("Today's briefing", "Page", () => { location.href = "/briefing/"; }, "/briefing/");
        add("Add a spend or upload a statement", "Action", () => { location.href = "/expenses/"; });
        add("Upload a document", "Action", () => { location.href = "/documents/"; });
        add("Switch light or dark appearance", "Action", () => document.getElementById("workspaceTheme")?.click());
        if (pinned && linkFor(location.pathname)) add(favourites.includes(location.pathname) ? "Remove this page from favourites" : "Add this page to favourites", "Action", () => toggleFavourite(location.pathname));
        tabs.forEach(t => add(t.label, "Tab on this page", () => select(t), "tab:" + t.id));
        main?.querySelectorAll("h2").forEach(h => {
            const label = h.textContent.trim().replace(/\s+/g, " ");
            if (!/^[A-Za-z]/.test(label) || h.closest(".modal")) return;
            add(label, tabFor(h)?.label ? `Section · ${tabFor(h).label}` : "Section", () => { reveal(h); h.scrollIntoView({block: "start"}); }, "h2:" + label);
        });
        return out;
    }
    function render() {
        const words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        shown = items.filter(i => words.every(w => (i.label + " " + i.hint).toLowerCase().includes(w))).slice(0, 40);
        active = Math.min(active, Math.max(shown.length - 1, 0));
        list.replaceChildren(...(shown.length ? shown.map((item, index) => {
            const li = document.createElement("li");
            li.id = `shell-option-${index}`; li.setAttribute("role", "option"); li.setAttribute("aria-selected", String(index === active));
            const hint = document.createElement("small"); hint.textContent = item.hint;
            li.append(item.label, hint);
            li.addEventListener("mousedown", event => { event.preventDefault(); run(index); });
            return li;
        }) : [Object.assign(document.createElement("li"), {className: "shell-palette-empty", textContent: "Nothing matches. Try another word."})]));
        input.setAttribute("aria-activedescendant", shown.length ? `shell-option-${active}` : "");
        list.querySelector('[aria-selected="true"]')?.scrollIntoView({block: "nearest"});
    }
    function open() {
        opener = document.activeElement; items = collect(); input.value = ""; active = 0;
        palette.hidden = false; render(); input.focus();
    }
    function close() { palette.hidden = true; opener?.focus?.(); }
    function run(index) { const item = shown[index]; if (!item) return; close(); item.run(); }
    trigger.addEventListener("click", open);
    document.getElementById("navSearch")?.addEventListener("click", open);
    input.addEventListener("input", () => { active = 0; render(); });
    input.addEventListener("keydown", event => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); active = (active + (event.key === "ArrowDown" ? 1 : -1) + shown.length) % Math.max(shown.length, 1); render(); }
        else if (event.key === "Enter") { event.preventDefault(); run(active); }
        else if (event.key === "Escape") { event.preventDefault(); close(); }
        else if (event.key === "Tab") event.preventDefault();  // focus stays in the dialog
    });
    palette.addEventListener("mousedown", event => { if (event.target === palette) close(); });
    document.addEventListener("keydown", event => {
        const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName) || event.target.isContentEditable;
        if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "k") { event.preventDefault(); palette.hidden ? open() : close(); }
        else if (event.key === "/" && !typing && palette.hidden) { event.preventDefault(); open(); }
    });
})();
