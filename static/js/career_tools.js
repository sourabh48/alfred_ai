// Find jobs, My profile and the inbox check on the Career page (Career Ops modes, owner approval 2026-11-18).
(function () {
    const $ = id => document.getElementById(id), e = Alfred.escapeHtml, URL = "/api/career/tools/", BOOK = "/api/career/applications/";
    if (!$("careerToolsFeedback")) return;
    let retroRules = [], retroText = "", quiet = 0, people = [];
    const found = new Map();  // source -> its jobs; one results list shows them all, the newest search first

    function say(text, kind = "success") {
        // One message box, moved to where the owner is looking: the open dialog or the open tab.
        const box = $("careerToolsFeedback"), holder = $("careerFeedbackHolder");
        const home = document.querySelector("#careerRoot dialog[open] [data-dialog-body]") || document.querySelector("#careerRoot .page-tab-panel:not([hidden])") || $("careerRoot");
        if (holder.parentElement !== home) home.prepend(holder);
        holder.classList.remove("d-none");
        box.className = `alert alert-${kind} mb-0`;
        box.textContent = text;
        clearTimeout(quiet);
        if (kind === "success") quiet = setTimeout(() => holder.classList.add("d-none"), 12000);
    }

    function post(body, button, done) {
        if (button) button.disabled = true;
        return Alfred.fetchJSON(URL, { method: "POST", body: body instanceof FormData ? body : JSON.stringify(body) })
            .then(data => { render(data); if (done) done(data.result); return data; })
            .catch(error => say(error.message, "danger"))
            .finally(() => { if (button) button.disabled = false; });
    }

    const factList = (facts, name, checked) => facts.length ? `<ul class="list-unstyled small mb-2">${facts.map(f => `<li class="form-check">
        <input class="form-check-input" type="checkbox" id="${name}-${e(f.id)}" data-${name}="${e(f.id)}" ${checked ? "checked" : ""}>
        <label class="form-check-label" for="${name}-${e(f.id)}"><span class="badge text-bg-light me-1">${e(f.kind)}</span>${e(f.text)}
            <span class="muted"> · ${e(f.source)}</span></label></li>`).join("")}</ul>` : "";

    function render(data) {
        const p = data.profile;
        $("careerProfileBody").innerHTML = `${p.facts.length ? `<p class="small fw-semibold mb-1">Kept (${p.facts.length}). Untick to drop one.</p>${factList(p.facts, "profile-kept", true)}` : ""}
            ${p.new.length ? `<p class="small fw-semibold mb-1">New from your CV (${p.new.length}). Tick the true ones.</p>${factList(p.new, "profile-new", false)}` : ""}
            ${p.facts.length || p.new.length ? `<button class="btn btn-outline-secondary btn-sm" type="button" id="careerProfileSave">Save my profile</button>` : `<p class="small mb-0">Upload your CV to build your profile.</p>`}
            <p class="small muted mt-2 mb-0">${e(p.basis)}${p.saved_at ? ` Saved ${e(new Date(p.saved_at).toLocaleString())}.` : ""}</p>`;
        if (!$("careerGithubUser").value && data.github) $("careerGithubUser").value = data.github;
        $("careerRepliesCheck").disabled = !data.replies_ready;
        if (!data.replies_ready) $("careerRepliesNote").textContent = "To check for replies here, choose your Career email address in Settings and allow ALFRED to read it.";
        const s = data.sponsor || {};
        $("careerSponsorStatus").innerHTML = `Folder: <code>${e(s.imports_folder || "")}</code>. ${s.built_at
            ? `Read ${e(s.files.map(f => f.file).join(", "))} on ${e(new Date(s.built_at).toLocaleString())}: ${Alfred.formatNumber(s.employers)} employers.`
            : "No file read yet."}${s.waiting && s.waiting.length ? ` In the folder: ${e(s.waiting.join(", "))}.` : ""}`;
        const registry = data.registry || {};
        $("careerRegistryCredit").innerHTML = registry.boards
            ? `${Alfred.formatNumber(registry.boards)} known company job boards. <a href="${Alfred.safeHref(registry.credit_url)}" target="_blank" rel="noopener noreferrer">${e(registry.credit)}</a>`
            : "";
        const companies = data.companies || [], daily = data.daily || {new: []}, search = daily.search;
        const looks = [companies.length ? `the ${companies.length === 1 ? "company" : `${companies.length} companies`} you watch` : "",
            search ? `your job-site search${search.query ? ` for “${search.query}”` : ""}` : ""].filter(Boolean).join(" and ");
        $("careerDailyNote").innerHTML = !looks ? "Watch a company, or repeat a job-site search, and ALFRED looks for new jobs once a day."
            : !daily.ready && !search?.query ? "Save your job role in My profile and ALFRED looks for new jobs once a day."
            : `Once a day ALFRED checks ${e(looks)} for new jobs. ${daily.checked_on ? `Last checked ${e(careerDay(daily.checked_on))}: ${daily.new.length ? `${daily.new.length} new this week, listed below` : "nothing new this week"}.` : "The first check sets the starting point."}
            ${daily.failed?.length ? ` Could not read ${e(daily.failed.slice(0, 5).join(", "))}${daily.failed.length > 5 ? ` and ${daily.failed.length - 5} more` : ""}.` : ""}
            ${search ? ' <button type="button" class="btn btn-link btn-sm p-0 align-baseline" id="careerDailyStop">Stop the daily search</button>' : ""}`;
        $("careerCompaniesBody").innerHTML = companies.length
            ? `<ul class="small mb-0">${companies.map(c => `<li>${e(c.name)} <span class="muted">(${e(c.board)})</span>
                <button type="button" class="btn btn-link btn-sm p-0 ms-1" data-company-remove="${e(c.name)}" aria-label="Stop watching ${e(c.name)}">Remove</button>${companyTools(c.name)}</li>`).join("")}</ul>`
            : '<p class="small mb-0">You are not watching a company yet. Search for one above.</p>';
    }

    function profileSave(button) {
        const keep = [...document.querySelectorAll("[data-profile-new]:checked, [data-github]:checked")].map(b => b.dataset.profileNew || b.dataset.github);
        const drop = [...document.querySelectorAll("[data-profile-kept]:not(:checked), [data-profile-new]:not(:checked)")]
            .map(b => b.dataset.profileKept || b.dataset.profileNew);
        const username = document.querySelector("[data-github]:checked") ? $("careerGithubUser").value.trim() : "";
        post({ operation: "profile_save", keep, drop, username }, button, () => {
            $("careerGithubBody").innerHTML = "";
            say("Profile saved.");
        });
    }

    const placesLine = result => (result.places || []).length
        ? `<p class="small mb-1"><span class="fw-semibold">Where they are:</span> ${result.places.map(p => `${e(p.place)} ${e(p.count)}`).join(" · ")}</p>` : "";

    // Rare tools, offered on the company they are about.
    const companyTools = name => ` · <button type="button" class="btn btn-link btn-sm p-0" data-company-tool="careerSponsorTool" data-company="${e(name)}" aria-label="US visa sponsor history of ${e(name)}">US visa history</button>
        · <button type="button" class="btn btn-link btn-sm p-0" data-company-tool="careerGambitTool" data-company="${e(name)}" aria-label="Pitch a role to ${e(name)}">Pitch a role</button>`;

    function showJobs(source, jobs) {
        found.delete(source);
        found.set(source, jobs);
        renderJobs();
    }

    const OLD_DAYS = 45;  // same as posting_checks.OLD_DAYS
    const plain = text => String(text || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
    const isOld = job => Date.now() - Date.parse(job.posted) > OLD_DAYS * 864e5;  // no date: never old

    // One job on several sites becomes one row that keeps every link. Two places in the same site's list, or two cities, stay apart.
    function mergeSites(jobs) {
        const rows = [];
        jobs.forEach(job => {
            const [company, title, place] = [job.company, job.title, job.location].map(plain);
            const same = company && title && rows.find(row => {
                const other = plain(row.location);
                return plain(row.company) === company && plain(row.title) === title && (!place || !other || place.includes(other) || other.includes(place))
                    && ![...row.sources, ...row.also.map(a => a.source)].some(name => job.sources.includes(name));
            });
            if (!same) rows.push({ ...job, also: [] });
            else {
                same.also.push(...job.sources.map(source => ({ source, url: job.url, location: job.location })));
                same.saved = same.saved || job.saved;
                same.found = same.found || job.found;
            }
        });
        return rows;
    }

    function renderJobs() {
        const jobs = new Map();
        [...found].reverse().forEach(([, list]) => list.forEach(job => {
            const same = jobs.get(job.url);
            if (!same) jobs.set(job.url, { ...job, sources: [job.source] });
            else if (!same.sources.includes(job.source)) same.sources.push(job.source);
        }));
        const shown = mergeSites([...jobs.values()]);
        const knows = job => people.filter(p => p.company && p.company.toLowerCase() === (job.company || "").toLowerCase()).map(p => p.name);
        $("careerJobResults").innerHTML = shown.length ? `<p class="small muted mb-1">${shown.length} job${shown.length === 1 ? "" : "s"} from your searches.
            <button type="button" class="btn btn-link btn-sm p-0 align-baseline" id="careerJobsClear">Clear</button></p>
            <ul class="career-rows mb-3">${shown.map(job => `<li class="career-job"><div>
                <a class="fw-semibold" href="${Alfred.safeHref(job.url)}" target="_blank" rel="noopener noreferrer">${e(job.title)}</a>
                <div class="small muted">${[job.company, job.location, job.remote ? "Remote" : "", job.posted ? `posted ${job.posted}` : "", job.saved ? "already saved" : ""].filter(Boolean).map(e).join(" · ")}</div>
                ${job.also.length ? `<div class="small">Also on ${job.also.map(a => `<a href="${Alfred.safeHref(a.url)}" target="_blank" rel="noopener noreferrer">${e(a.source)}</a>${a.location ? ` (${e(a.location)})` : ""}`).join(", ")}</div>` : ""}
                ${isOld(job) ? `<div class="small">Posted over ${OLD_DAYS} days ago: it may be filled.</div>` : ""}
                ${job.company ? "" : '<div class="small">The site did not name the employer: find out who it is before you send anything.</div>'}
                ${knows(job).length ? `<div class="small">You know ${e(knows(job).join(", "))} here.</div>` : ""}
                <div>${job.found ? '<span class="cc-chip">New</span> ' : ""}${job.sources.map(name => `<span class="cc-chip">${e(name)}</span>`).join(" ")}</div></div>
                <button type="button" class="btn btn-outline-primary btn-sm" data-role-check="${e(job.url)}" aria-label="Check ${e(job.title)} against my CV">Check against my CV</button></li>`).join("")}</ul>` : "";
    }

    function sites(result) {
        showJobs("sites", result.roles);
        $("careerSitesBody").innerHTML = `${result.roles.length ? placesLine(result)
            : `<p class="empty-state small p-3 mb-2 text-center">No job on these sites matches "${e(result.query)}"${result.filters.remote ? ", remote only" : ""}${result.filters.days ? `, posted in the last ${e(result.filters.days)} days` : ""} right now.</p>`}
            ${result.more ? `<p class="small muted mb-1">${e(result.more)} more not shown.</p>` : ""}
            ${result.failed.length ? `<p class="small muted mb-1">Could not read: ${e(result.failed.join(", "))}.</p>` : ""}
            <p class="small mb-1">These sites refuse automated readers; search them yourself:
                ${result.links.map(l => `<a href="${Alfred.safeHref(l.url)}" target="_blank" rel="noopener noreferrer">${e(l.site)}</a>`).join(" · ")}</p>
            <button type="button" class="btn btn-outline-secondary btn-sm mb-2" id="careerDailyStart">Repeat this search every day</button>
            <p class="small muted mb-0">${e(result.basis)}</p>`;
        Object.assign($("careerDailyStart").dataset, {query: result.query, area: $("careerSitesArea").value, remote: result.filters.remote ? "1" : ""});
    }

    function showImport(plan, file) {
        const say_ = {import: "to add", tracked: "already in your applications", repeat: "repeated in the file", not_applied: "saved but not applied yet (left out)",
            unknown_stage: "with a stage ALFRED does not know (left out)", incomplete: "without a company or role (left out)"};
        const rows = plan.rows.filter(row => row.outcome === "import"), unknown = [...new Set(plan.rows.filter(row => row.outcome === "unknown_stage").map(row => row.said))];
        $("careerImportDatesBox").hidden = !plan.slash_dates;
        if (plan.slash_dates) $("careerImportDates").value = plan.day_first ? "day" : "month";
        $("careerImportBody").innerHTML = `<ul class="small mb-2">${Object.entries(say_).filter(([key]) => plan.counts[key]).map(([key, words]) => `<li>${plan.counts[key]} ${words}</li>`).join("")}</ul>
            ${unknown.length ? `<p class="small mb-2">Unknown stages: ${e(unknown.slice(0, 8).join(", "))}. Rename them in the file, for example to Applied or Rejected.</p>` : ""}
            ${rows.length ? `<ul class="small mb-2">${rows.slice(0, 8).map(row => `<li>${e(row.title)} at ${e(row.company)}: ${e(careerStageLabel(row.stage).toLowerCase())}, ${row.undated ? "no date in the file, so today" : e(careerDay(row.on))}</li>`).join("")}</ul>
            ${rows.length > 8 ? `<p class="small muted mb-2">and ${rows.length - 8} more.</p>` : ""}
            <button type="button" class="btn btn-primary btn-sm" id="careerImportConfirm">Add ${rows.length} application${rows.length === 1 ? "" : "s"}</button>` : ""}`;
        $("careerImportConfirm")?.addEventListener("click", event => sendImport(file, event.currentTarget, true));
    }

    function sendImport(file, button, confirm = false) {
        const body = new FormData();
        body.append("file", file);
        if (!$("careerImportDatesBox").hidden) body.append("dates", $("careerImportDates").value);
        if (confirm) body.append("confirm", "true");
        button.disabled = true;
        return Alfred.fetchJSON(BOOK, { method: "POST", body }).then(plan => {
            if (!confirm) return showImport(plan, file);
            $("careerImportForm").reset(); $("careerImportBody").innerHTML = ""; $("careerImportDatesBox").hidden = true;
            return added(`${plan.added} application${plan.added === 1 ? "" : "s"} added.`);
        }).catch(error => say(error.message, "danger")).finally(() => { button.disabled = false; });
    }

    function added(text) {
        $("careerAddTool").close();
        $("careerTrackerSearch").value = ""; $("careerTrackerSearch").dispatchEvent(new Event("input"));  // a search may hide what was just added
        return loadCareerTracker().then(() => showCareerFeedback("careerOutcomeListFeedback", text, "success"));
    }

    function roles(result) {
        showJobs("companies", result.roles.map(role => ({ ...role, source: `${role.company}'s own board` })));
        const links = (result.links || []).filter(l => l.url);
        $("careerCompaniesNotes").innerHTML = `${result.roles.length ? placesLine(result)
            : `<p class="small mb-1">No open roles match your target roles${result.filters && result.filters.remote ? ", remote only" : ""}${result.filters && result.filters.days ? `, posted in the last ${e(result.filters.days)} days` : ""} right now.</p>`}
            ${result.more ? `<p class="small muted mb-1">${e(result.more)} more not shown.</p>` : ""}
            ${result.failed.length ? `<p class="small muted mb-1">Could not read: ${e(result.failed.join(", "))}.</p>` : ""}
            ${links.length ? `<p class="small mb-1">Open these careers pages yourself:</p>
            <ul class="small mb-1">${links.map(l => `<li><a href="${Alfred.safeHref(l.url)}" target="_blank" rel="noopener noreferrer">${e(l.company)}</a>
                <span class="muted">(${e(l.board)}${l.board === "Workday" ? ": its bot check refuses automated readers" : ""})</span></li>`).join("")}</ul>` : ""}
            <p class="small muted mb-0">${e(result.basis)}${result.targets.length ? ` Matching: ${e(result.targets.join(", "))}.` : " No target roles set, so every role is listed."}</p>`;
    }

    document.addEventListener("click", event => {
        const save = event.target.closest("#careerProfileSave, #careerGithubSave");
        if (save) profileSave(save);
        const watch = event.target.closest("[data-company-watch]");
        if (watch) post({ operation: "companies_add", names: watch.dataset.companyWatch }, watch, r => {
            const found = r.results.find(x => x.board);
            say(found ? `Watching ${found.name}.` : `${watch.dataset.companyWatch} lists no open jobs on its board right now.`, found ? "success" : "warning");
        });
        const remove = event.target.closest("[data-company-remove]");
        if (remove) post({ operation: "company_remove", name: remove.dataset.companyRemove }, remove, () => say("Removed."));
        const check = event.target.closest("[data-role-check]");
        if (check) {
            $("careerJobUrl").value = check.dataset.roleCheck;
            $("careerJobUrl").focus();
            $("careerJobMatchForm").requestSubmit();
        }
        const source = event.target.closest("button[data-source]");  // Career uses data-source without a value elsewhere
        if (source) document.querySelectorAll("button[data-source]").forEach(button => {
            button.setAttribute("aria-pressed", String(button === source));
            $(button.dataset.source).hidden = button !== source;
        });
        const daily = event.target.closest("#careerDailyStart, #careerDailyStop");
        if (daily) post({ operation: "daily_search", on: daily.id === "careerDailyStart", query: daily.dataset.query, area: daily.dataset.area, remote: daily.dataset.remote === "1" },
            daily, r => say(r.search ? "ALFRED repeats this search once a day and lists only new jobs." : "The daily search is off."));
        if (event.target.closest("#careerJobsClear")) { found.clear(); renderJobs(); $("careerSources").querySelector("[aria-pressed=true]").focus(); }
        const tool = event.target.closest("[data-company-tool]");
        if (tool) {
            const field = $(tool.dataset.companyTool === "careerSponsorTool" ? "careerSponsorCompany" : "careerGambitCompany");
            field.value = tool.dataset.company;
            $(tool.dataset.companyTool).showModal();
        }
        event.target.closest("[data-dialog-close]")?.closest("dialog").close();
        const gambitSave = event.target.closest("#careerGambitSave");
        if (gambitSave) {
            gambitSave.disabled = true;
            Alfred.fetchJSON("/api/career/recruiter-match/", { method: "POST", body: JSON.stringify({ message_text: gambitSave.dataset.posting }) })
                .then(() => { say("Saved. It is in Applications, ready for you to approve."); loadCareerTracker(); })
                .catch(error => { gambitSave.disabled = false; say(error.message, "danger"); });
        }
        const lead = event.target.closest("[data-lead-analyse]");
        if (lead) {  // CAREER-04: the chosen inbox email and its JD file go through the same recruiter intake as a paste
            lead.disabled = true;
            Alfred.fetchJSON("/api/career/recruiter-match/", { method: "POST", body: JSON.stringify({ mail_id: lead.dataset.leadAnalyse }) })
                .then(() => { lead.textContent = "Analysed and saved"; say("Saved. It is in your applications, ready for you to approve."); loadCareerTracker(); })
                .catch(error => { lead.disabled = false; say(error.message, "danger"); });
        }
        const apply = event.target.closest("#careerRetroApply");
        if (apply) {
            const rules = [...document.querySelectorAll("[data-retro]:checked")].map(b => retroRules[Number(b.dataset.retro)]);
            if (!rules.length) { say("Tick at least one rule.", "warning"); return; }
            post({ operation: "retro_apply", corrections: retroText, rules }, apply, r => {
                $("careerRetroBody").innerHTML = "";
                say(`Applied ${r.applied} rule(s). Your triage brief now starts from them.`);
            });
        }
    });

    $("careerAddForm").addEventListener("submit", event => {
        event.preventDefault();
        const form = event.currentTarget, button = event.submitter;
        button.disabled = true;
        Alfred.fetchJSON(BOOK, { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(form))) })
            .then(() => { form.reset(); return added("Added to your applications."); })
            .catch(error => say(error.message, "danger")).finally(() => { button.disabled = false; });
    });
    $("careerImportForm").addEventListener("submit", event => { event.preventDefault(); sendImport($("careerImportFile").files[0], event.submitter); });
    $("careerImportFile").addEventListener("change", () => { $("careerImportBody").innerHTML = ""; $("careerImportDatesBox").hidden = true; });
    $("careerImportDates").addEventListener("change", event => { if (event.target.value) sendImport($("careerImportFile").files[0], event.target); });

    $("careerGithubForm").addEventListener("submit", event => {
        event.preventDefault();
        post({ operation: "github", username: $("careerGithubUser").value.trim() }, event.submitter, r => {
            $("careerGithubBody").innerHTML = r.suggestions.length
                ? `<p class="small fw-semibold mb-1">On your public GitHub but not in your CV. Tick the true ones.</p>${factList(r.suggestions, "github", false)}
                   <button class="btn btn-outline-secondary btn-sm" type="button" id="careerGithubSave">Add ticked items to my profile</button>`
                : '<p class="small mb-0">Nothing new: your CV already mentions everything on your public GitHub.</p>';
        });
    });
    $("careerCompaniesForm").addEventListener("submit", event => {
        event.preventDefault();
        post({ operation: "companies_add", names: $("careerCompanyNames").value }, event.submitter, r => {
            const missed = r.results.filter(x => !x.board && !x.unknown_link && !x.unchecked).map(x => x.name);
            const late = r.results.filter(x => x.unchecked).map(x => x.name);
            const links = r.results.filter(x => x.unknown_link).length;
            const unlisted = r.results.filter(x => x.board && x.in_registry === false).map(x => x.name);
            $("careerCompanyNames").value = "";
            say(late.length ? `ALFRED ran out of time before it could check: ${late.join(", ")}. Add ${late.length > 1 ? "them" : "it"} again.`
                : links ? `ALFRED could not read any jobs at ${links > 1 ? "those links" : "that link"}. Paste the page that lists the jobs, or the company's name.`
                : missed.length ? `No job board with open jobs found for: ${missed.join(", ")}. Try the company search above.`
                : `Job boards found.${unlisted.length ? ` ${unlisted.join(", ")} ${unlisted.length > 1 ? "are" : "is"} not in the built-in company list, so only the boards found here are read.` : ""}`,
                missed.length || links || late.length ? "warning" : "success");
        });
    });
    $("careerRepliesCheck").addEventListener("click", event => post({ operation: "replies" }, event.currentTarget, r => {
        careerReplies = {};
        [...r.replies].sort((a, b) => a.on.localeCompare(b.on)).forEach(m => { careerReplies[m.opportunity_id] = m; });
        renderCareerTracker();
        const leads = r.leads || [], count = Object.keys(careerReplies).length;
        $("careerLeads").innerHTML = `${leads.length ? `<h3 class="career-rows-title">New recruiter emails (${leads.length})</h3><ul class="career-rows">${leads.map(m => `<li class="career-job"><div>
            <span class="fw-semibold">${e(m.subject)}</span><div class="small muted">${e(m.on)} · ${e(m.from_name || m.from)}${m.attachment ? " · has an attachment" : ""} · because it says “${e(m.because)}”</div></div>
            <button type="button" class="btn btn-outline-primary btn-sm" data-lead-analyse="${e(m.mail_id)}">Analyse${m.attachment ? " email and job description" : " this email"}</button></li>`).join("")}</ul>` : ""}
            <p class="small muted mt-2 mb-0">${e(r.basis)}</p>`;
        say(count ? `${count} application${count === 1 ? " has" : "s have"} a reply. Nothing changes until you confirm it.`
            : "No replies about your saved applications in the last 30 days.", count ? "success" : "info");
    }));
    $("careerSponsorImport").addEventListener("click", event => {
        say("Reading the LCA files. A full year can take a few minutes.", "info");
        post({ operation: "sponsor_import" }, event.currentTarget, r => say(`Read ${Alfred.formatNumber(r.employers)} employers.`));
    });
    $("careerSponsorForm").addEventListener("submit", event => {
        event.preventDefault();
        post({ operation: "sponsor_check", company: $("careerSponsorCompany").value }, event.submitter, r => {
            const label = { active: "Active sponsor", staffing: "Mostly third-party placements", weak: "Rare or old filings" };
            $("careerSponsorBody").innerHTML = `${r.matches.length ? `<ul class="list-unstyled small mb-2">${r.matches.map(m => `<li class="mb-2">
                <span class="fw-semibold">${e(m.name)}</span>: ${e(label[m.tier])}<br>
                <span class="muted">${Alfred.formatNumber(m.filings)} H-1B filings, ${Alfred.formatNumber(m.certified)} certified, latest ${e(m.latest || "unknown")}. ${e(m.why)}</span></li>`).join("")}</ul>` : ""}
                <p class="small muted mb-0">${e(r.basis)}</p>`;
        });
    });
    $("careerOpenRoles").addEventListener("click", event => post({ operation: "open_roles", remote: $("careerRolesRemote").checked,
        recent: $("careerRolesRecent").checked }, event.currentTarget, roles));
    $("careerSitesForm").addEventListener("submit", event => {
        event.preventDefault();
        post({ operation: "job_sites", query: $("careerSitesQuery").value, remote: $("careerSitesRemote").checked, area: $("careerSitesArea").value,
               recent: $("careerSitesRecent").checked }, event.submitter, sites);
    });
    $("careerCompanySearchForm").addEventListener("submit", event => {
        event.preventDefault();
        post({ operation: "companies_search", query: $("careerCompanySearch").value }, event.submitter, r => {
            const found = r.companies;
            $("careerCompanySearchBody").innerHTML = found.length
                ? `<ul class="small mb-2">${found.map(c => `<li>${e(c.name)} <span class="badge text-bg-light">${e(c.board)}</span>
                    <button type="button" class="btn btn-link btn-sm p-0 ms-1" data-company-watch="${e(c.name)}" aria-label="Watch ${e(c.name)}">Watch</button></li>`).join("")}</ul>`
                : `<p class="empty-state small p-3 mb-2 text-center">No known company matches "${e(r.query)}". Type its name below and ALFRED will look for its board.</p>`;
        });
    });
    $("careerAlertForm").addEventListener("submit", event => {
        event.preventDefault();
        post({ operation: "linkedin_alert", text: $("careerAlertText").value }, event.submitter, r => {
            showJobs("alert", r.jobs.map(job => ({ ...job, title: job.title || "LinkedIn job", source: "LinkedIn alert" })));
            $("careerAlertBody").innerHTML = `<p class="small muted mb-0">${e(r.basis)}</p>`;
        });
    });
    $("careerIntrosForm").addEventListener("submit", event => {
        event.preventDefault();
        const body = new FormData();
        body.append("operation", "warm_intros");
        body.append("file", $("careerIntrosFile").files[0]);
        post(body, event.submitter, r => {
            people = r.people;
            renderJobs();
            const label = { exact: "same company", strong: "same company", maybe: "maybe: check the company" };
            $("careerIntrosBody").innerHTML = `${r.people.length ? `<ul class="small mb-1">${r.people.map(p => `<li>${p.url ? `<a href="${Alfred.safeHref(p.url)}" target="_blank" rel="noopener noreferrer">${e(p.name)}</a>` : e(p.name)}
                <span class="muted"> · ${p.position ? `${e(p.position)}, ` : ""}${e(p.works_at)} · for ${e(p.company)} (${e(label[p.match])})</span></li>`).join("")}</ul>`
                : `<p class="small mb-1">None of your ${Alfred.formatNumber(r.read, 0)} connections works at your ${e(r.companies)} saved or watched companies.</p>`}
                ${r.more ? `<p class="small muted mb-1">${e(r.more)} more not shown.</p>` : ""}<p class="small muted mb-0">${e(r.basis)}</p>`;
        });
    });
    $("careerFundedForm").addEventListener("submit", event => {
        event.preventDefault();
        post({ operation: "funded", area: $("careerFundedArea").value }, event.submitter, r => {
            $("careerFundedBody").innerHTML = `${r.companies.length ? `<ul class="small mb-1">${r.companies.map(c => `<li><span class="fw-semibold">${e(c.company)}</span>${[c.amount, c.round].filter(Boolean).map(x => ` · ${e(x)}`).join("")}
                <a href="${Alfred.safeHref(c.url)}" target="_blank" rel="noopener noreferrer">${e(c.headline)}</a> <span class="muted">(${e(c.source)}, ${e(c.published)})</span>
                <button type="button" class="btn btn-link btn-sm p-0 ms-1" data-company-watch="${e(c.company)}" aria-label="Watch ${e(c.company)}">Watch</button>${companyTools(c.company)}</li>`).join("")}</ul>`
                : `<p class="small mb-1">No funding headline found for "${e(r.area)}". Try a broader word.</p>`}<p class="small muted mb-0">${e(r.basis)}</p>`;
        });
    });
    $("careerGambitForm").addEventListener("submit", event => {
        event.preventDefault();
        say("Your local AI is writing a proposal. This takes up to a minute.", "info");
        post({ operation: "gambit", company: $("careerGambitCompany").value, role: $("careerGambitRole").value, notes: $("careerGambitNotes").value },
            event.submitter, g => {
                const list = (title, items) => items.length ? `<p class="small fw-semibold mb-1">${title}</p><ul class="small mb-2">${items.map(x => `<li>${e(x)}</li>`).join("")}</ul>` : "";
                $("careerGambitBody").innerHTML = `<h3 class="h6">${e(g.title)} at ${e(g.company)}</h3>${list("Why they need it", g.why_they_need_it)}
                    ${list("Responsibilities", g.responsibilities)}${list("Requirements", g.requirements)}
                    ${g.pitch ? `<p class="small mb-2"><span class="fw-semibold">Pitch:</span> ${e(g.pitch)}</p>` : ""}
                    <button class="btn btn-outline-secondary btn-sm" type="button" id="careerGambitSave">Save as an opportunity</button>
                    <p class="small muted mt-2 mb-0">${e(g.basis)}</p>`;
                $("careerGambitSave").dataset.posting = g.posting;
                say("Proposal ready. Check every line before you use it.");
            });
    });
    $("careerRetroForm").addEventListener("submit", event => {
        event.preventDefault();
        retroText = $("careerRetroText").value;
        say("Your local AI is reading your corrections. This takes up to a minute.", "info");
        post({ operation: "retro", corrections: retroText }, event.submitter, r => {
            retroRules = r.rules;
            const label = rule => rule.field === "remote_ok" ? `Remote work: ${rule.value ? "yes" : "no"}`
                : rule.field === "pay_floor" ? `Pay floor: ${rule.currency} ${Alfred.formatNumber(rule.value, 0)}`
                : `${rule.action === "add" ? "Add" : "Remove"} “${rule.value}” ${rule.action === "add" ? "to" : "from"} ${rule.field.replaceAll("_", " ")}`;
            $("careerRetroBody").innerHTML = r.rules.length ? `<ul class="list-unstyled small mb-2">${r.rules.map((rule, i) => `<li class="form-check">
                <input class="form-check-input" type="checkbox" id="careerRetro-${i}" data-retro="${i}" checked>
                <label class="form-check-label" for="careerRetro-${i}">${e(label(rule))}${rule.why ? ` <span class="muted">· ${e(rule.why)}</span>` : ""}</label></li>`).join("")}</ul>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerRetroApply">Apply ticked rules</button>
                <p class="small muted mt-2 mb-0">${e(r.basis)}</p>`
                : `<p class="small mb-0">No rule ALFRED can apply came out of that. Name the role, place, company or pay you mean.</p>`;
            say(r.rules.length ? "Rules ready. Untick any you do not want." : "No rules found.", r.rules.length ? "success" : "warning");
        });
    });
    Alfred.fetchJSON(URL).then(data => {
        render(data);
        if (data.daily?.new.length) showJobs("daily", data.daily.new);
    }).catch(error => say(error.message, "danger"));
})();
