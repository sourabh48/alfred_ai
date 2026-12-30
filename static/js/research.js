/* Research workspace: start a run, follow its tasks, read its claims with citations, export, re-check. All page text from
   sources is untrusted and escaped; only https links become links. */
(() => {
    const esc = value => Alfred.escapeHtml(String(value ?? ""));
    const $ = id => document.getElementById(id);
    const API = "/api/ai/research/";
    const OPEN = ["queued", "running"];
    const TONE = {VERIFIED: "success", PARTIALLY_VERIFIED: "info", SINGLE_SOURCE: "secondary", CONFLICTING: "danger",
                  UNVERIFIED: "secondary", OUTDATED: "warning", INFERRED: "info"};
    let current = null, timer = null;

    const say = text => { $("researchStatus").textContent = text; };
    const words = value => String(value || "").replaceAll("_", " ").toLowerCase();
    const link = (url, text) => /^https:\/\//i.test(url || "") ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>` : esc(text);
    const cite = list => list.map(c => ` <a href="#source${c.n}" aria-label="Source ${c.n}: ${esc(c.title)}">[${c.n}]</a>`).join("");

    function claim(c, index) {
        return `<li class="mb-3"><p class="mb-1"><span class="badge text-bg-${TONE[c.status] || "secondary"}">${esc(words(c.status))}</span>${c.gap ? ' <span class="badge text-bg-warning">gap</span>' : ""} ${esc(c.text)}${cite(c.support)}</p>
            ${c.against.length ? `<p class="small mb-1">Disagreeing: ${c.against.map(a => `“${esc(a.quote)}”${cite([a])}`).join(" ")}</p>` : ""}
            <p class="small mb-0">${esc(c.reasons.join(" "))}${c.status === "VERIFIED" ? ` <button type="button" class="btn btn-sm btn-outline-primary" data-remember="${index}">Save to memory</button>` : ""}</p></li>`;
    }

    // Free and unlimited: your own browser asks the search engine; ALFRED never reads or keeps its results.
    const ENGINES = [["Google", "https://www.google.com/search?q="], ["Bing", "https://www.bing.com/search?q="], ["DuckDuckGo", "https://duckduckgo.com/?q="]];
    const elsewhere = question => `<p class="small">Search this yourself: ${ENGINES.map(([name, url]) => link(url + encodeURIComponent(question), name)).join(" · ")}</p>`;

    function report(run) {
        const busy = OPEN.includes(run.status);
        const tasks = run.tasks.map(t => `<li>${esc(words(t.provider))}${t.params.query ? `: ${esc(t.params.query)}` : ""}${t.params.url ? `: ${link(t.params.url, t.params.url)}` : ""}${t.params.name ? `: ${esc(t.params.name)}` : ""} · <strong>${esc(t.status)}</strong>${t.error ? ` (${esc(words(t.error))})` : ""}</li>`).join("");
        const sources = run.sources.map((s, i) => `<li id="source${i + 1}" class="mb-2">${link(s.url, s.title || s.url)} <span class="small">· ${esc(s.category)} · ${esc(s.domain)} · read ${esc((s.retrieved_at || "").slice(0, 10) || "date unknown")}${s.published_at ? ` · dated ${esc(s.published_at.slice(0, 10))}` : ""}</span><br><span class="small">${esc(s.excerpt)}</span></li>`).join("");
        const conflicts = run.claims.filter(c => c.status === "CONFLICTING").length;
        return `<p><strong>${esc(run.question)}</strong><br><span class="small">${esc(run.kind_label)} · ${esc(run.status)} · ${esc(run.stage)}${run.error ? ` · ${esc(words(run.error))}` : ""}</span></p>
            <p class="d-flex flex-wrap gap-2">${busy ? '<button type="button" class="btn btn-sm btn-outline-secondary" data-cancel>Stop research</button>'
                : `<button type="button" class="btn btn-sm btn-outline-primary" data-recheck>Check again now</button><a class="btn btn-sm btn-outline-secondary" href="${API}${run.id}/export/">Export report</a>`}</p>
            ${elsewhere(run.question)}
            ${run.blocked.length ? `<div class="alert alert-warning">Not available: ${esc(run.blocked.map(words).join(", "))}. The findings below leave these out.${run.blocked.includes("no_tavily_key") ? ' <a href="/settings/">Add your free Tavily key in Settings</a> to search the web.' : ""}</div>` : ""}
            ${run.earlier.length ? `<p class="small">You researched something like this before: ${run.earlier.map(e => `<button type="button" class="btn btn-link btn-sm p-0 align-baseline" data-open="${e.id}">${esc(e.question)} (${esc((e.completed_at || "").slice(0, 10))}${e.outdated ? `, ${e.outdated} now outdated` : ""})</button>`).join(" ")}</p>` : ""}
            <h3 class="h5">Findings${conflicts ? ` · ${conflicts} in dispute` : ""}</h3>
            <ol>${run.claims.map(claim).join("") || `<li>${busy ? "Findings appear when the research finishes." : "No finding could be drawn from the sources."}</li>`}</ol>
            <details${busy ? " open" : ""}><summary>What ALFRED did (${run.tasks.length} steps, ${esc(run.usage.paid_calls || 0)} paid lookups)</summary><ul>${tasks}</ul></details>
            <details class="mt-2" open><summary>Sources (${run.sources.length})</summary><ol>${sources}</ol></details>`;
    }

    function show(run) {
        current = run;
        $("researchReport").hidden = false;
        Alfred.setHTMLIfChanged("researchBody", report(run));
        clearTimeout(timer);
        if (OPEN.includes(run.status)) follow(run.id, 3000);
        else history().catch(fail);
    }

    // One missed answer must not leave a running search looking stuck: say so and ask again a little later.
    function follow(id, wait, missed = false) {
        timer = setTimeout(() => open(id).then(() => { if (missed) say(""); }, error => {
            if (current?.id !== id) return;
            fail(error);
            if (!(error.status < 500)) follow(id, 15000, true);
        }), wait);
    }

    const open = async id => show((await Alfred.fetchJSON(`${API}${id}/`)).run);
    const fail = error => say(error.message || "Research is unavailable right now.");

    async function history() {
        const {runs} = await Alfred.fetchJSON(API);
        Alfred.setHTMLIfChanged("researchHistory", runs.map(r => `<li class="mb-1"><button type="button" class="btn btn-link p-0 text-start" data-open="${r.id}">${esc(r.question)}</button> <span class="small">· ${esc(r.status)} · ${esc(r.created_at.slice(0, 10))}</span></li>`).join("") || "<li>No research yet.</li>");
        return runs;
    }

    async function start(question) {
        const body = {question};
        say("Starting…");
        const {run} = await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify(body)});
        say("Research started. It runs in the background; you can leave this page.");
        show(run);
        await history();
    }

    async function handle(button) {
        if (button.dataset.open) await open(button.dataset.open);
        if (button.hasAttribute("data-recheck")) await start(current.question);
        if (button.hasAttribute("data-cancel")) show((await Alfred.fetchJSON(`${API}${current.id}/`, {method: "POST", body: JSON.stringify({operation: "cancel"})})).run);
        if (button.dataset.remember) {
            const found = current.claims[Number(button.dataset.remember)];
            await Alfred.fetchJSON("/api/ai/memories/", {method: "POST", body: JSON.stringify({content: {statement: found.text, checked_on: current.completed_at},
                provenance: {source: found.support[0].url}, sensitivity: "public", verified: true})});
            say("Saved to your memories with its source.");
        }
    }

    function listSites({sites}) {
        Alfred.setHTMLIfChanged("researchSites", sites.map(s => `<li class="d-flex flex-wrap gap-2 align-items-center mb-1">${link(s.url, s.url)} <span class="small">${s.pages} pages read${s.waiting ? ` · ${s.waiting} waiting` : ""}${s.problem ? ` · could not read: ${esc(words(s.problem))}` : ""}</span> <button type="button" class="btn btn-sm btn-outline-secondary" data-remove-site="${Number(s.id)}" aria-label="Remove ${esc(s.url)}">Remove</button></li>`).join("") || "<li>No sites yet.</li>");
    }

    async function changeSites(body) {
        const note = $("researchSiteStatus");
        try {
            listSites(await Alfred.fetchJSON(`${API}sites/`, body && {method: "POST", body: JSON.stringify(body)}));
            note.textContent = body && !body.remove ? "Added. Reading starts within two minutes and carries on in the background." : "";
            return true;
        } catch (error) {
            note.textContent = error.message || "Your site list is unavailable right now.";
            return false;
        }
    }

    $("researchSiteForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await changeSites({url: $("researchSite").value.trim()})) $("researchSite").value = "";
    });
    $("researchStarter").addEventListener("click", () => changeSites({starter: true}));
    document.addEventListener("click", event => {
        const button = event.target.closest("[data-remove-site]");
        if (button) changeSites({remove: Number(button.dataset.removeSite)});
    });
    changeSites();
    setInterval(() => document.hidden || changeSites(), 20000);
    $("researchForm").addEventListener("submit", event => {
        event.preventDefault();
        start($("researchQuestion").value.trim()).catch(fail);
    });
    document.addEventListener("click", event => {
        const button = event.target.closest("[data-open], [data-recheck], [data-cancel], [data-remember]");
        if (button) handle(button).catch(fail);
    });
    history().then(runs => runs.length && open(runs[0].id)).catch(fail);
})();
