let salaryChart;
let stopCareerMockInterview = () => {};
// Each practice or mock request gets a ticket; a reply whose ticket is no longer the newest, or whose form left the page
// (the owner opened another job), is dropped so it can never show or save another job's questions.
let careerPracticeTicket = 0;
window.addEventListener("pagehide", () => stopCareerMockInterview());
let careerSimulationBaseline = null;
let careerOpeningFilters = { country: "", state: "" };
let careerApplications = [];           // the tracker's lines
let careerReplies = {};                // newest inbox reply per application, after "Check my inbox"
let careerStageFilter = "all";
let careerRowsShown = 10;
let careerSearchText = "";
let careerOpenApplication = null;      // the opportunity on screen, if one is open
let careerOpenTicket = 0;

document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("careerRoot")) {
        return;
    }

    document.getElementById("careerProfileForm").addEventListener("submit", submitCareerProfile);
    document.getElementById("careerResumeForm").addEventListener("submit", submitCareerResume);
    document.getElementById("careerJobMatchForm").addEventListener("submit", submitCareerJobMatch);
    document.getElementById("careerRecruiterForm").addEventListener("submit", submitCareerRecruiterLead);
    document.getElementById("careerRecruiterResumeReload").addEventListener("click", loadCareerResumeChoices);
    loadCareerResumeChoices();
    document.getElementById("careerSimulationForm").addEventListener("submit", submitCareerSimulation);
    document.getElementById("careerOpeningCountryFilter")?.addEventListener("change", updateCareerOpeningFilters);
    document.getElementById("careerOpeningStateFilter")?.addEventListener("change", updateCareerOpeningFilters);
    document.getElementById("careerTracker").addEventListener("click", handleCareerTrackerClick);
    document.getElementById("careerTrackerSearch").addEventListener("input", event => {
        careerSearchText = event.target.value.trim().toLowerCase(); careerRowsShown = 10;
        renderCareerTracker();
    });
    document.getElementById("careerDetailHead").addEventListener("click", handleCareerDetailClick);
    document.getElementById("careerDetailBack").addEventListener("click", closeCareerApplication);
    document.getElementById("careerPatternsLoad").addEventListener("click", loadCareerPatterns);
    document.getElementById("careerStoriesLoad").addEventListener("click", loadCareerStoryBank);
    loadCareerTracker();
    loadCareerDashboard();
    Alfred.enableLiveRefresh("career-live", loadCareerDashboard, { rootId: "careerRoot" });
});

function loadCareerDashboard(options = {}) {
    Alfred.setPageBusy("careerRoot", true, { label: "Loading career intelligence" });
    const query = careerDashboardQueryString();
    return Alfred.fetchJSON(`/api/career/dashboard/${query}`)
        .then(data => {
            if (query !== careerDashboardQueryString()) {
                return;
            }
            // A response can arrive after the owner opens sources or starts editing.
            if (options.live && Alfred.shouldPauseLiveRefresh(document.getElementById("careerRoot"))) {
                return false;
            }
            const profile = data.profile || {};
            const projection = data.projection || {};
            careerSimulationBaseline = projection;
            const timing = data.career_timing || {};
            renderCareerHero(profile, projection, timing);
            renderCareerSummary(profile, projection, data.latest_resume, data.latest_job_analysis, data.market, timing, data.experience_check);
            renderCareerChart(projection.projections || []);
            renderCareerInsights(projection.insights || [projection.message || "No projections yet."], data.market?.insights || [], timing);
            renderCareerMacroContext(projection.macro_context || {}, projection.projection_basis || {});
            renderCareerEvidence([...(projection.evidence || []), ...(data.market?.evidence || []), data.openings_evidence].filter(Boolean));
            renderCareerTiming(timing);
            renderCareerDataPipeline(data.data_pipeline || {});
            renderCareerSnapshot(profile);
            renderCareerProjectionTable(projection || {});
            renderResumePanel(data.latest_resume);
            renderJobMatchPanel(data.latest_job_analysis);
            renderCompensationBenchmark(data.compensation_benchmark || {});
            renderStudyPlan(data.study_recommendations || {});
            renderLayoffNews(data.market?.layoff_news || []);
            renderOpeningFilters(data.opening_filters || {}, data.active_opening_filters || careerOpeningFilters);
            renderOpenings(data.openings || [], data.opening_counts || {});
            renderSimulationPanel();
            if (!options.live && !options.preserveEdits) {
                hydrateCareerForm(profile);
                hydrateSimulationForm(profile, projection);
            }
            Alfred.clearPageAlert("careerRoot");
        })
        .catch(error => {
            Alfred.upsertPageAlert("careerRoot", error.message, "danger");
        })
        .finally(() => Alfred.setPageBusy("careerRoot", false));
}

function careerDashboardQueryString() {
    const params = new URLSearchParams();
    if (careerOpeningFilters.country) {
        params.set("country", careerOpeningFilters.country);
    }
    if (careerOpeningFilters.state) {
        params.set("state", careerOpeningFilters.state);
    }
    const query = params.toString();
    return query ? `?${query}` : "";
}

function updateCareerOpeningFilters(event) {
    const target = event.currentTarget;
    if (target.id === "careerOpeningCountryFilter") {
        careerOpeningFilters.country = target.value || "";
        careerOpeningFilters.state = "";
    } else {
        careerOpeningFilters.state = target.value || "";
    }
    loadCareerDashboard({ preserveEdits: true });
}

function renderOpeningFilters(filters, active) {
    careerOpeningFilters = {
        country: active?.country || careerOpeningFilters.country || "",
        state: active?.state || careerOpeningFilters.state || "",
    };
    const countrySelect = document.getElementById("careerOpeningCountryFilter");
    const stateSelect = document.getElementById("careerOpeningStateFilter");
    if (!countrySelect || !stateSelect) {
        return;
    }

    const countries = Array.isArray(filters?.countries) ? filters.countries : [];
    const statesByCountry = filters?.states_by_country || {};
    Alfred.setHTML(countrySelect, `<option value="">All countries</option>${countries.map(country => `
        <option value="${Alfred.escapeHtml(country)}"${country === careerOpeningFilters.country ? " selected" : ""}>${Alfred.escapeHtml(country)}</option>
    `).join("")}`);

    const states = careerOpeningFilters.country ? (statesByCountry[careerOpeningFilters.country] || []) : [];
    if (!states.includes(careerOpeningFilters.state)) {
        careerOpeningFilters.state = "";
    }
    stateSelect.disabled = !states.length;
    Alfred.setHTML(stateSelect, `<option value="">All states</option>${states.map(state => `
        <option value="${Alfred.escapeHtml(state)}"${state === careerOpeningFilters.state ? " selected" : ""}>${Alfred.escapeHtml(state)}</option>
    `).join("")}`);
}

function renderCareerHero(profile, projection, timing) {
    const latest = (projection.projections || []).at(-1);
    document.getElementById("careerRoleValue").textContent = profile.role || "Profile pending";
    document.getElementById("careerIncomeValue").textContent = Number(projection.current_income) > 0 ? Alfred.formatCurrency(projection.current_income) : "Unavailable";
    const incomeConflict = document.getElementById("careerIncomeConflict");
    incomeConflict.textContent = projection.income_signals?.income_conflict?.message || "";
    incomeConflict.classList.toggle("d-none", !incomeConflict.textContent);
    if (!(projection.projections || []).length && projection.message) {
        document.getElementById("careerGrowthCopy").textContent = projection.message;
        return;
    }
    if (timing?.window_start && timing?.window_end) {
        document.getElementById("careerGrowthCopy").textContent = `${timing.summary} Window ${Alfred.formatDate(timing.window_start)} to ${Alfred.formatDate(timing.window_end)}.`;
        return;
    }
    document.getElementById("careerGrowthCopy").textContent = latest
        ? `Year 5 projection ${Alfred.formatCurrency(latest.projected_income)}`
        : (projection.message || "Create a profile to unlock projections.");
}

function renderCareerSummary(profile, projection, resume, jobAnalysis, market, timing, experience) {
    const latest = (projection.projections || []).at(-1);
    const projectionConfidence = projection.projection_confidence || {};
    const warnings = (experience?.warnings || []).map(text => `<span class="d-block text-warning mt-1" role="status">${Alfred.escapeHtml(text)}</span>`).join("");
    const suggested = experience?.suggested_profile_years;
    const apply = suggested == null ? "" : `<button type="button" class="btn btn-sm btn-outline-warning mt-1" data-use-experience="${Number(suggested)}">Use ${Alfred.formatNumber(suggested, 1)} years in my profile</button>`;
    const periods = (experience?.periods || []).map(period => `<li>${Alfred.escapeHtml(period.where || "Job")}: ${Alfred.escapeHtml(period.dates)} = ${period.months} months</li>`).join("");
    const working = experience ? `<details class="mt-1"><summary>How this is worked out</summary><ul class="small ps-3 mb-1">${periods}</ul>
        <span class="d-block small">Months that overlap count once: ${experience.months} months ÷ 12 = ${Alfred.formatNumber(experience.years, 1)} years, as of ${Alfred.formatDate(experience.as_of)}.</span></details>` : "";
    const cards = [
        { title: "Experience", value: `${Alfred.formatNumber(experience ? experience.years : profile.experience_years, 1)} yrs`,
          copy: `${Alfred.escapeHtml(profile.role || "Role pending")}${experience ? " · from your CV's job dates" : ""}${warnings}${apply}${working}` },
        { title: "Resume Parse", value: resume ? `${Alfred.formatNumber((resume.parse_confidence || 0) * 100, 0)}%` : "No resume", copy: resume ? (resume.parser_status_label || "Parsed") : "Upload a resume" },
        { title: "Rule-based Job Fit", value: jobAnalysis ? (jobAnalysis.fit_score == null ? "Unavailable" : `${Alfred.formatNumber(jobAnalysis.fit_score, 0)}/100`) : "No comparison", copy: jobAnalysis ? `${Alfred.escapeHtml(jobAnalysis.company || jobAnalysis.source_name || "Latest analysis")} · Not a hiring probability` : "Provide a job description" },
        {
            title: "Career Timing",
            value: timing?.readiness_score != null ? `${Alfred.formatNumber(timing.readiness_score, 0)}/100` : "Not enough data",
            copy: timing?.summary || projectionConfidence.summary || (latest ? `Year 5 projection ${Alfred.formatCurrency(latest.projected_income || 0)}` : "Projection pending"),
        },
    ];

    const summary = document.getElementById("careerSummaryCards");
    // The profile changes only when the owner presses the button.
    summary.onclick = event => {
        const button = event.target.closest("[data-use-experience]");
        if (!button) return;
        button.disabled = true;
        Alfred.fetchJSON("/api/career/", {method: "PATCH", body: JSON.stringify({experience_years: Number(button.dataset.useExperience)})})
            .then(() => loadCareerDashboard())
            .catch(error => {
                button.disabled = false;
                button.insertAdjacentHTML("afterend", `<span class="d-block text-danger small" role="alert">${Alfred.escapeHtml(error.message)}</span>`);
            });
    };
    Alfred.setHTML(summary, cards.map(card => `
        <article class="metric-card">
            <p class="metric-kicker">${card.title}</p>
            <h2 class="metric-value">${card.value}</h2>
            <div class="metric-caption">${card.copy}</div>
        </article>
    `).join(""));
}

function renderCareerChart(items) {
    const canvas = document.getElementById("salaryChart");
    salaryChart = Alfred.renderChart(salaryChart, canvas, {
        type: "line",
        data: {
            labels: items.map(item => `Year ${item.year}`),
            datasets: [{
                label: "Projected income",
                data: items.map(item => item.projected_income),
                fill: true,
                tension: 0.3,
            }],
        },
        options: {
            plugins: { legend: { display: false } },
        },
    });
}

function renderCareerInsights(projectionInsights, marketInsights, timing) {
    const target = document.getElementById("careerInsightList");
    const items = [...projectionInsights, ...(timing?.signals || []), ...marketInsights].slice(0, 7);
    Alfred.setHTML(target, items.map(item => `<li class="insight-item surface-card">${Alfred.escapeHtml(item)}</li>`).join(""));
}

function renderCareerSnapshot(profile) {
    Alfred.setHTML(document.getElementById("careerProfileSnapshot"), [
        ["Role", profile.role || "Profile pending"],
        ["Experience", `${Alfred.formatNumber(profile.experience_years, 1)} years`],
        ["Skills", profile.skills || "No skills listed yet."],
        ["Current income", Number(profile.last_salary) > 0 ? Alfred.formatCurrency(profile.last_salary, profile.salary_currency || "INR") : "Not recorded"],
    ].map(([label, value]) => `
        <div class="data-row">
            <div class="data-label">${label}</div>
            <div class="data-value">${Alfred.escapeHtml(String(value))}</div>
        </div>
    `).join(""));
}

function renderCareerProjectionTable(projection) {
    const target = document.getElementById("careerProjectionTable");
    const items = projection?.projections || [];
    const projectionConfidence = projection?.projection_confidence || {};
    const reasoning = Array.isArray(projection?.reasoning) ? projection.reasoning : [];
    if (!items.length) {
        Alfred.setHTML(target, `<div class="empty-state">Projection data is not available yet.</div>`);
        return;
    }

    const confidenceHeader = projectionConfidence?.label
        ? `
            <div class="mini-card">
                <div class="fw-semibold">${Alfred.escapeHtml(projectionConfidence.label)}</div>
                <div class="muted small mt-1">${Alfred.escapeHtml(
                    projectionConfidence.score != null
                        ? `${Alfred.formatNumber(projectionConfidence.score, 1)}/100`
                        : "Not attached"
                )}</div>
                <div class="muted small mt-2">${Alfred.escapeHtml(projectionConfidence.summary || "")}</div>
                <div class="muted small mt-2">${Alfred.escapeHtml(projectionConfidence.method || "")}</div>
            </div>
        `
        : "";

    const reasoningPanel = reasoning.length ? `
        <div class="mini-card">
            <div class="fw-semibold">Why the projection moves this way</div>
            <div class="muted small mt-1">${Alfred.escapeHtml(projection.explainability_note || "")}</div>
            <div class="data-stack mt-3">
                ${reasoning.map(item => `
                    <div class="data-row">
                        <div class="data-label">${Alfred.escapeHtml(item.label || "")}</div>
                        <div class="data-value">${Alfred.escapeHtml(item.detail || "")} <div class="muted small mt-1">${Alfred.escapeHtml(item.source || "")}</div></div>
                    </div>
                `).join("")}
            </div>
        </div>
    ` : "";

    Alfred.setHTML(target, `${confidenceHeader}${reasoningPanel}${items.map(item => `
        <div class="mini-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">Year ${item.year}</div>
                    <div class="muted small">Real ${Alfred.formatCurrency(item.real_income_estimate || item.projected_income)}</div>
                </div>
                <strong>${Alfred.formatCurrency(item.projected_income)}</strong>
            </div>
        </div>
    `).join("")}`);
}

function renderCareerMacroContext(context, basis) {
    Alfred.setHTML(document.getElementById("careerMacroContext"), [
        ["Unemployment", context.unemployment?.latest_value ?? "N/A", context.unemployment?.latest_year || "Latest available"],
        ["Inflation", context.inflation?.latest_value ?? "N/A", context.inflation?.latest_year || "Latest available"],
        ["Market 1M Return", context.market?.one_month_return_pct ?? "N/A", "India market snapshot"],
        ["Skill Count", basis.skills_count ?? 0, "Manual profile skill count"],
        ["Macro Drag", `${Alfred.formatNumber(basis.macro_drag || 0, 1)} pts`, "Pressure applied to growth rate"],
    ].map(([label, value, note]) => `
        <div class="data-row">
            <div class="data-label">${label}</div>
            <div class="data-value">${Alfred.escapeHtml(String(value))} <span class="muted small">${Alfred.escapeHtml(String(note))}</span></div>
        </div>
    `).join(""));
}

function renderCareerEvidence(items) {
    const target = document.getElementById("careerEvidenceList");
    const unique = dedupeEvidence(items);
    Alfred.setHTML(target, unique.length ? unique.map(item => `
        <div class="mini-card">
            <div class="fw-semibold">${Alfred.escapeHtml(item.title || item.source_name)}</div>
            <div class="muted small">${Alfred.escapeHtml(item.source_name || "Source")} | refreshed ${Alfred.formatDateTime(item.verified_at)}</div>
            <div class="muted small mt-2">${Alfred.escapeHtml(item.summary || "")}</div>
            <div class="mt-2"><a href="${Alfred.safeHref(item.source_url)}" target="_blank" rel="noopener">Open source</a></div>
        </div>
    `).join("") : `<div class="empty-state">No evidence records available yet.</div>`);
}

function renderCareerTiming(timing) {
    const target = document.getElementById("careerTimingPanel");
    if (!timing || (!timing.summary && !timing.window_start)) {
        Alfred.setHTML(target, `<div class="empty-state">Career timing guidance will appear once Alfred has enough profile, market, and financial data.</div>`);
        return;
    }

    Alfred.setHTML(target, `
        <div class="mini-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">${timing.readiness_score != null ? `Readiness ${Alfred.formatNumber(timing.readiness_score, 0)}/100` : "Readiness: not enough data yet"}</div>
                    <div class="muted small mt-1">${Alfred.escapeHtml(timing.summary || "")}</div>
                    <div class="muted small mt-2">${timing.window_start ? `Window ${Alfred.formatDate(timing.window_start)} to ${Alfred.formatDate(timing.window_end)} | ` : ""}review again on ${Alfred.formatDate(timing.next_review_date)}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(timing.next_step || "")}</div>
                </div>
                <span class="status-pill ${careerTone(timing.readiness_level)}">${Alfred.escapeHtml(timing.readiness_level === "insufficient_evidence" ? "needs data" : (timing.readiness_level || "guarded"))}</span>
            </div>
        </div>
        ${(timing.signals || []).length ? `<div class="mini-card surface-card">
            <div class="fw-semibold mb-2">Current signals</div>
            <ul class="insight-list mb-0">
                ${timing.signals.map(item => `<li class="insight-item surface-card">${Alfred.escapeHtml(item)}</li>`).join("")}
            </ul>
        </div>` : ""}
        <div class="mini-card surface-card">
            <div class="fw-semibold mb-2">${timing.readiness_score != null ? "What blocks a bigger move" : "What ALFRED still needs"}</div>
            <ul class="insight-list mb-0">
                ${(timing.blockers || []).map(item => `<li class="insight-item surface-card">${Alfred.escapeHtml(item)}</li>`).join("")}
            </ul>
        </div>
        ${(timing.moves || []).length ? `<div class="mini-card">
            <div class="fw-semibold mb-2">Recommended move types</div>
            <div class="data-stack">
                ${timing.moves.map(item => `
                    <div class="data-row">
                        <div class="data-label">${Alfred.escapeHtml(item.label)}</div>
                        <div class="data-value"><span class="status-pill ${careerTone(item.status)}">${Alfred.escapeHtml(item.status)}</span> <span class="muted small">${Alfred.escapeHtml(item.note || "")}</span></div>
                    </div>
                `).join("")}
            </div>
        </div>` : ""}
    `);
}

function renderCareerDataPipeline(pipeline) {
    const target = document.getElementById("careerDataPipeline");
    const sections = [
        ["Collected", pipeline.collection || []],
        ["Processed", pipeline.processing || []],
        ["Verified", pipeline.verification || []],
        ["Current State", pipeline.current_state || []],
    ].filter(([, items]) => items.length);

    Alfred.setHTML(target, sections.length ? sections.map(([label, items]) => `
        <div class="mini-card">
            <div class="fw-semibold mb-2">${Alfred.escapeHtml(label)}</div>
            <ul class="insight-list mb-0">
                ${items.map(item => `<li class="insight-item">${Alfred.escapeHtml(item)}</li>`).join("")}
            </ul>
        </div>
    `).join("") : `<div class="empty-state">Collection and processing details are not available yet.</div>`);
}

function renderResumePanel(resume) {
    const target = document.getElementById("careerResumePanel");
    if (!resume) {
        Alfred.setHTML(target, `<div class="empty-state">No parsed resume yet. Upload one to unlock stronger strengths, weaknesses, and job-fit analysis.</div>`);
        return;
    }
    const payload = resume.extracted_payload || {};
    const skillChips = (payload.skills || []).length
        ? `<div class="d-flex flex-wrap gap-2 mt-2">${payload.skills.map(skill => `<span class="status-pill neutral">${Alfred.escapeHtml(skill)}</span>`).join("")}</div>`
        : `<div class="muted small mt-2">No skill list extracted.</div>`;
    const linksBlock = (payload.links || []).length
        ? `<div class="mt-3">${payload.links.slice(0, 4).map(link => `<div><a href="${Alfred.safeHref(link)}" target="_blank" rel="noopener">${Alfred.escapeHtml(link)}</a></div>`).join("")}</div>`
        : `<div class="muted small mt-3">No portfolio, LinkedIn, or project link detected.</div>`;
    const extractionMethod = payload.extraction_method
        ? payload.extraction_method.replaceAll("_", " ")
        : "unknown";
    const extractionNotes = (payload.extraction_notes || []).length
        ? `<div class="muted small mt-2">${Alfred.escapeHtml(payload.extraction_notes.join(" "))}</div>`
        : "";
    Alfred.setHTML(target, `
        <div class="mini-card">
            <div class="fw-semibold">${Alfred.escapeHtml(resume.file_name || "Latest resume")}</div>
            <div class="muted small">${Alfred.escapeHtml(resume.parser_status_label || "Parsed")} | confidence ${Alfred.formatNumber((resume.parse_confidence || 0) * 100, 0)}%</div>
            <div class="muted small mt-2">${Alfred.escapeHtml(resume.summary || "")}</div>
            <div class="muted small mt-2">Role ${Alfred.escapeHtml(payload.role || "Unknown")} | Experience ${payload.experience_years ? `${Alfred.formatNumber(payload.experience_years, 1)} years` : "not stated in the CV"}</div>
            <div class="muted small mt-2">Extraction path ${Alfred.escapeHtml(extractionMethod)}</div>
            ${skillChips}
            <div class="mt-3">
                <div class="fw-semibold small mb-2">Strengths</div>
                ${renderCareerBulletList(resume.strengths)}
            </div>
            <div class="mt-3">
                <div class="fw-semibold small mb-2">Weaknesses</div>
                ${renderCareerBulletList(resume.weaknesses)}
            </div>
            <div class="mt-3">
                <div class="fw-semibold small mb-2">Detected links</div>
                ${linksBlock}
            </div>
            ${extractionNotes}
            ${resume.parser_status !== "parsed" && (payload.role || payload.experience_years || (payload.skills || []).length) ? `
            <div class="mt-3">
                ${payload.profile_confirmed_at ? `<div class="muted small">You confirmed these details for your profile.</div>` : `
                <div class="muted small mb-2">This read was weak, so your profile was not changed. If the details above are right, you can use them; empty profile fields are filled and skills are added.</div>
                <button type="button" class="btn btn-outline-primary btn-sm" id="careerResumeUseDetails">Use these details in my profile</button>`}
                <div id="careerResumeUseFeedback" class="d-none alert mt-2 mb-0" role="status" aria-live="polite"></div>
            </div>` : ""}
        </div>
    `);
    const useButton = document.getElementById("careerResumeUseDetails");
    if (useButton) useButton.addEventListener("click", () => {
        useButton.disabled = true;
        Alfred.fetchJSON(`/api/career/resumes/${resume.id}/use-details/`, {method: "POST", body: "{}"})
            .then(data => {
                showCareerFeedback("careerResumeUseFeedback", data.detail, "success");
                loadCareerDashboard();
            })
            .catch(error => {
                useButton.disabled = false;
                showCareerFeedback("careerResumeUseFeedback", error.message, "danger");
            });
    });
}

function renderCareerBulletList(value) {
    const items = String(value || "")
        .split("\n")
        .map(item => item.trim())
        .filter(Boolean);
    if (!items.length) {
        return `<div class="muted small">None detected.</div>`;
    }
    return `<ul class="insight-list mb-0">${items.map(item => `<li class="insight-item">${Alfred.escapeHtml(item)}</li>`).join("")}</ul>`;
}

function renderJobMatchPanel(analysis) {
    const target = document.getElementById("careerJobMatchPanel");
    if (!analysis) {
        Alfred.setHTML(target, `<div class="empty-state">No job link analyzed yet.</div>`);
        return;
    }
    const payload = analysis.extracted_payload || {};
    const fit = payload.fit || {};
    const sourcesOpen = target.querySelector('[data-fit-sources]')?.open || false;
    const compensation = payload.compensation_benchmark || {};
    let jobHref = "";
    try {
        const url = new URL(analysis.apply_url || analysis.job_url);
        if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password) jobHref = url.href;
    } catch (_) { /* A missing or malformed source is displayed without an active link. */ }
    Alfred.setHTML(target, `
        <div class="mini-card surface-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(analysis.job_title || "Job role")} <span class="muted small">${Alfred.escapeHtml(analysis.company || analysis.source_name || "")}</span></div>
                    <div class="muted small">${Alfred.escapeHtml(analysis.location || "Location not detected")}</div>
                    <div class="muted small mt-1">Source ${Alfred.escapeHtml(payload.job_snapshot?.source_kind || "job_page")} | ${Alfred.escapeHtml(analysis.source_document_name || "Saved job source")}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(analysis.summary || "")}</div>
                    <div class="muted small mt-2"><strong>Matched listed terms${fit.sources?.length ? " [1, 2]" : ""}:</strong> ${fit.matched_skills?.length ? Alfred.escapeHtml(fit.matched_skills.join(", ")) : "No overlap established."}</div>
                    <div class="muted small mt-2"><strong>Not listed in saved skills${fit.sources?.length ? " [1, 2]" : ""}:</strong> ${fit.missing_skills?.length ? Alfred.escapeHtml(fit.missing_skills.join(", ")) : "No additional term extracted; this does not confirm full coverage."}</div>
                    <div class="small mt-2" data-fit-uncertainty>${(fit.uncertainty || ["Legacy comparison has no saved uncertainty or source references; analyze it again before relying on the score."]).map(item => `<p class="mb-1">${Alfred.escapeHtml(item)}</p>`).join("")}</div>
                    <details class="mt-3 text-break" data-fit-sources ${sourcesOpen ? "open" : ""}>
                        <summary>Saved comparison sources</summary>
                        <div class="small mt-2">Captured with this analysis; not live or independently verified source claims.</div>
                        ${(fit.sources || []).map((source, index) => `<div class="mt-2 small"><strong>[${index + 1}] ${Alfred.escapeHtml(source.label || source.kind)}</strong>
                            <div>${Alfred.escapeHtml(source.kind || "")} ${source.record_id ? `record ${Alfred.escapeHtml(source.record_id)}` : ""} · Saved skills: ${Alfred.escapeHtml((source.skills || []).join(", ") || "Unavailable")}</div>
                            <div>Experience field: ${source.experience_years == null ? "Unavailable" : Alfred.escapeHtml(source.experience_years)} years</div>
                            ${source.excerpt ? `<blockquote class="mt-2 mb-0">${Alfred.escapeHtml(source.excerpt)}</blockquote>` : ""}</div>`).join("") || "No saved source references."}
                    </details>
                    <div class="muted small mt-2"><strong>Compensation:</strong> ${compensation.available ? Alfred.escapeHtml(`${formatCompensationAmount(compensation.market_min_annual, compensation.currency)} to ${formatCompensationAmount(compensation.market_max_annual || compensation.market_min_annual, compensation.currency)} annual`) : "No salary-bearing evidence detected yet."}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(analysis.strengths || "")}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(analysis.gaps || "")}</div>
                    <div class="mt-2">${jobHref ? `<a href="${Alfred.escapeHtml(jobHref)}" target="_blank" rel="noopener">Open job link</a>` : "Job link unavailable"}</div>
                </div>
                <div class="text-end">
                    <div class="metric-value" style="font-size:1.6rem;">${analysis.fit_score == null ? "Unavailable" : `${Alfred.formatNumber(analysis.fit_score, 0)}/100`}</div>
                    <div class="muted small">Rule-based fit</div>
                    <div class="mt-2 muted small">Risk ${Alfred.formatNumber(analysis.market_risk_score || 0, 0)}/100</div>
                </div>
            </div>
        </div>
    `);
}

const CAREER_STAGES = ["evaluated", "applied", "responded", "assessment", "interview", "offer", "rejected", "discarded", "hired"];
const CAREER_CLOSE_REASONS = {salary_too_low: "Pay too low", hybrid_required: "Office days required", tech_stack_mismatch: "Skills do not match",
    seniority_mismatch: "Level too high or too low", geo_restriction: "Place or work permit", company_culture: "Company not for me",
    posting_closed: "Posting closed", no_answer: "No answer", better_offer: "Took another offer"};
const careerStageLabel = stage => stage ? stage.charAt(0).toUpperCase() + stage.slice(1) : "No stage set";

// ---- Applications tracker: one line per company, the plain stage, and the one next step -------------------------------------
const CAREER_GROUPS = {ready: ["Ready to approve", "waiting"], sent: ["Sent", "info"], replied: ["Replied", "info"],
    interview: ["Interview", "accent"], offer: ["Offer", "active"], closed: ["Closed", "never"]};

function careerDay(value) {
    const day = new Date(`${value}T00:00`);
    return Number.isNaN(day.getTime()) ? "Unknown"
        : day.toLocaleDateString(undefined, {day: "numeric", month: "short", ...(day.getFullYear() === new Date().getFullYear() ? {} : {year: "numeric"})});
}

function careerPill(row) {
    const [label, tone] = CAREER_GROUPS[row.group];
    return `<span class="cc-pill cc-pill-${tone}">${label}${row.group === "closed" ? `: ${careerStageLabel(row.stage).toLowerCase()}` : ""}</span>`;
}

// An interview or test date needs preparing first; after a week without an answer it becomes a follow-up like the others.
const careerFollowUpDue = row => row.follow_up.status === "due" && (["applied", "responded"].includes(row.stage) || row.quiet_days >= 7);

// The next step: [button text, step opened with the application].
function careerNextStep(row) {
    if (row.follow_up.status === "unavailable") return ["Review the dates", "history"];
    if (careerFollowUpDue(row)) return ["Write follow-up", "email:follow_up"];
    return {ready: ["Approve and send", "email:hr_application"], interview: ["Prepare for interview", "prep"], offer: ["Read the offer", "offer"],
        replied: row.stage === "assessment" ? ["Prepare for interview", "prep"] : ["Write a reply", "email:recruiter_reply"]}[row.group] || null;
}

function loadCareerTracker() {
    return Alfred.fetchJSON("/api/career/tracker/").then(data => {
        careerApplications = data.applications;
        renderCareerTracker();
    }).catch(() => {
        document.getElementById("careerTrackerRows").innerHTML = '<p class="small mb-0" role="status">Your applications could not load. Refresh this page to try again; saved records have not been changed.</p>';
    }).finally(() => { document.getElementById("careerTracker").dataset.loaded = "true"; });
}

function careerTrackerRow(row) {
    const e = Alfred.escapeHtml, found = careerReplies[row.id], company = row.company || "Company not recorded";
    // a reply older than the last recorded event is no longer the last thing that happened
    const reply = found && (found.suggested_stage || !row.last || found.on >= row.last.on) ? found : null;
    const damaged = row.follow_up.status === "unavailable", next = careerNextStep(row), due = careerFollowUpDue(row);
    const last = reply ? `Reply on ${careerDay(reply.on)}: ${reply.category}${reply.because ? ` (“${reply.because}”)` : ""}`
        : damaged ? "Dates need review. None were guessed and your record is unchanged."
        : row.last ? `${row.last.what}, ${careerDay(row.last.on)}` : row.group === "ready" ? "Checked against your CV" : "Unknown";
    const wait = reply ? "" : due ? `No answer for ${row.quiet_days} day${row.quiet_days === 1 ? "" : "s"}. ${row.follow_up.sent_in_stage ? `${row.follow_up.sent_in_stage} follow-up${row.follow_up.sent_in_stage === 1 ? "" : "s"} sent. ` : ""}`
        : row.closes ? (row.closes.days_left < 0 ? `The posting said it closed on ${careerDay(row.closes.on)}. `
            : `Apply by ${careerDay(row.closes.on)}${row.closes.days_left <= 7 ? row.closes.days_left ? ` (${row.closes.days_left} day${row.closes.days_left === 1 ? "" : "s"} left)` : " (today)" : ""}. `)
        : row.follow_up.status === "cold" ? "No answer after your follow-ups; probably closed. "
        : row.group === "sent" && row.follow_up.due_on ? `Wait until ${careerDay(row.follow_up.due_on)}, then follow up. ` : "";
    const button = reply?.suggested_stage
        ? `<button type="button" class="btn btn-primary btn-sm" data-reply-apply="${row.id}">Move to ${e(careerStageLabel(reply.suggested_stage).toLowerCase())}</button>`
        : next ? `<button type="button" class="btn ${due || damaged ? "btn-primary" : "btn-outline-primary"} btn-sm" data-open="${row.id}" data-step="${next[1]}" aria-label="${e(`${next[0]}: ${company}`)}">${next[0]}</button>`
        : `<button type="button" class="btn btn-outline-secondary btn-sm" data-open="${row.id}" aria-label="${e(`Open ${company}`)}">Open</button>`;
    return `<li class="career-row" data-application="${row.id}">
        <div class="career-row-who"><button type="button" class="career-row-open" data-open="${row.id}">${e(company)}</button>
            <span class="muted">${e(row.job_title || "Role not recorded")}${row.location ? ` · ${e(row.location)}` : ""}</span></div>
        <div>${careerPill(row)}</div>
        <div><span class="career-row-key">Sent</span> ${row.sent_on ? careerDay(row.sent_on) : row.group === "ready" ? "Not yet" : "Unknown"}</div>
        <div class="career-row-last">${wait ? `<strong class="${due || (row.closes && row.closes.days_left <= 7) ? "is-due" : ""}">${wait}</strong>` : ""}<span class="career-row-key">Last</span> ${e(last)}</div>
        <div class="career-row-next">${button}</div></li>`;
}

function renderCareerTracker() {
    const counts = {all: careerApplications.length};
    careerApplications.forEach(row => { counts[row.group] = (counts[row.group] || 0) + 1; });
    document.getElementById("careerStageFilters").innerHTML = [["all", "All"], ...Object.entries(CAREER_GROUPS).map(([key, [label]]) => [key, label])]
        .map(([key, label]) => `<button type="button" class="career-chip" data-stage-filter="${key}" aria-pressed="${key === careerStageFilter}">${label} <strong>${counts[key] || 0}</strong></button>`).join("");
    const target = document.getElementById("careerTrackerRows");
    document.getElementById("careerTrackerTools").hidden = !careerApplications.length;
    if (!careerApplications.length) {
        target.innerHTML = `<div class="empty-state">No applications yet. Find a job or paste a job link, and it appears here ready for you to approve.
            <div class="mt-2"><button type="button" class="btn btn-primary btn-sm" data-find-jobs>Find jobs</button>
                <button type="button" class="btn btn-link btn-sm" data-add-application>Add one you already sent</button></div></div>`;
        return;
    }
    const chosen = careerApplications.filter(row => (careerStageFilter === "all" || row.group === careerStageFilter)
        && `${row.company} ${row.job_title} ${row.location}`.toLowerCase().includes(careerSearchText));
    const section = row => careerReplies[row.id]?.suggested_stage ? 0 : careerFollowUpDue(row) ? 1 : row.follow_up.status === "unavailable" ? 2 : 3;
    const lists = [[], [], [], []];
    chosen.forEach(row => lists[section(row)].push(row));
    lists[1].sort((a, b) => a.follow_up.due_on.localeCompare(b.follow_up.due_on));
    const order = ["ready", "offer", "interview", "replied", "sent", "closed"];  // what needs the owner first, closed last
    lists[3].sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group));
    const titles = ["Replies to confirm", "Follow-ups due", "Dates to check", lists[0].length + lists[1].length + lists[2].length ? "Everything else" : ""];
    const ids = ["careerRepliesFound", "careerFollowUpsDue", "careerFollowUpsUnavailable", "careerOtherApplications"];
    let left = careerRowsShown;
    target.innerHTML = chosen.length ? lists.map((rows, i) => {
        const shown = rows.slice(0, left); left -= shown.length;
        return shown.length ? `<section id="${ids[i]}">${titles[i] ? `<h3 class="career-rows-title">${titles[i]} (${rows.length})</h3>` : ""}<ul class="career-rows">${shown.map(careerTrackerRow).join("")}</ul></section>` : "";
    }).join("") + (chosen.length > careerRowsShown ? `<button type="button" class="btn btn-link btn-sm px-0 mt-2" data-more-rows>Show more (${chosen.length - careerRowsShown} left)</button>` : "")
        : careerSearchText ? `<div class="empty-state">No application here matches "${Alfred.escapeHtml(careerSearchText)}".</div>`
        : `<div class="empty-state">Nothing at this stage. <button type="button" class="btn btn-link btn-sm p-0 align-baseline" data-stage-filter="all">Show all applications</button></div>`;
}

function handleCareerTrackerClick(event) {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset.stageFilter) {
        careerStageFilter = button.dataset.stageFilter; careerRowsShown = 10;
        renderCareerTracker();
        document.querySelector(`#careerStageFilters [data-stage-filter="${careerStageFilter}"]`).focus();  // the chips were redrawn
    } else if ("moreRows" in button.dataset) {
        const next = careerRowsShown;
        careerRowsShown += 20;
        renderCareerTracker();
        document.querySelectorAll("#careerTrackerRows .career-row-open")[next]?.focus();
    } else if (button.id === "careerAddOpen" || "addApplication" in button.dataset) {
        document.getElementById("careerAddOn").value ||= new Date().toLocaleDateString("en-CA");  // the local day as YYYY-MM-DD
        document.getElementById("careerAddTool").showModal();
    } else if ("findJobs" in button.dataset) {
        document.getElementById("careerSitesQuery").focus();
    } else if (button.dataset.replyApply) {
        const id = button.dataset.replyApply, reply = careerReplies[id];
        button.disabled = true;
        Alfred.fetchJSON(`/api/career/job-analyses/${id}/application/`, {method: "POST", body: JSON.stringify({stage: reply.suggested_stage, ...(reply.on ? {on: reply.on} : {})})})
            .then(() => {
                delete careerReplies[id];
                showCareerFeedback("careerOutcomeListFeedback", `${reply.company || "The application"} is now at ${careerStageLabel(reply.suggested_stage).toLowerCase()}.`, "success");
                return loadCareerTracker();
            })
            .catch(error => { button.disabled = false; showCareerFeedback("careerOutcomeListFeedback", error.message, "danger"); });
    } else if (button.dataset.open) {
        openCareerApplication(button.dataset.open, button.dataset.step);
    }
}

function openCareerApplication(id, step = "") {
    const ticket = ++careerOpenTicket;
    return Alfred.fetchJSON(`/api/career/job-analyses/${id}/`).then(item => {
        if (ticket !== careerOpenTicket) return;  // another application was opened meanwhile
        document.getElementById("careerTracker").hidden = document.getElementById("careerProgress").hidden = true;
        document.getElementById("careerApplicationDetail").hidden = false;
        document.getElementById("careerOutcomeListFeedback").classList.add("d-none");
        document.querySelectorAll("#careerApplicationDetail > details").forEach(box => { box.open = false; });
        careerOpenApplication = null;  // a freshly opened application starts with its panels closed and no draft
        document.getElementById("careerEmailPanel").replaceChildren();
        renderCareerOutcomeForm(item);
        const title = document.getElementById("careerDetailTitle");
        title.focus({preventScroll: true});
        document.getElementById("careerApplicationDetail").scrollIntoView({block: "start"});
        if (step) runCareerStep(step);
    }).catch(error => showCareerFeedback("careerOutcomeListFeedback", error.message, "danger"));
}

function closeCareerApplication() {
    const id = careerOpenApplication?.id;
    careerOpenTicket++;
    document.getElementById("careerApplicationDetail").hidden = true;
    document.getElementById("careerTracker").hidden = document.getElementById("careerProgress").hidden = false;
    renderCareerOutcomeForm(null);
    return loadCareerTracker().then(() => {
        const row = document.querySelector(`.career-row-open[data-open="${id}"]`);
        if (row?.offsetParent) row.focus();  // not if the owner has gone to another tab meanwhile
    });
}

function runCareerStep(step) {
    const [kind, email] = step.split(":"), show = element => element?.scrollIntoView({block: "start"});
    if (kind === "email") {
        document.getElementById("careerKitEmailKind").value = email;
        document.getElementById("careerKitEmail").click();
    } else if (kind === "prep") {
        document.getElementById("careerInterviewPrep")?.setAttribute("open", "");
        show(document.getElementById("careerInterviewPrepPanel"));
    } else if (kind === "offer") {
        document.getElementById("careerKit").open = true;
        show(document.getElementById("careerOfferForm"));
        document.getElementById("careerOfferText").focus({preventScroll: true});
    } else if (kind === "history") {
        document.getElementById("careerHistoryReviewOpen").click();
    }
}

function renderCareerDetailHead(item) {
    const e = Alfred.escapeHtml, company = item.company || "Company not recorded", row = item.application.tracker;
    const next = careerNextStep(row), link = openingSourceLink(item.job_url);
    document.getElementById("careerDetailHead").innerHTML = `<div class="d-flex flex-wrap justify-content-between align-items-start gap-2">
            <div><h2 class="page-section-title mb-0" id="careerDetailTitle" tabindex="-1">${e(company)}</h2>
                <p class="page-section-copy mb-0">${e(item.job_title || "Role not recorded")}${item.location ? ` · ${e(item.location)}` : ""}${row.group === "ready" && item.closes ? ` · ${item.closes.days_left < 0 ? "closed" : "closes"} ${careerDay(item.closes.on)}` : ""}</p></div>${careerPill(row)}</div>
        <div class="d-flex flex-wrap gap-2 mt-3">
            ${next ? `<button type="button" class="btn btn-primary btn-sm" data-step="${next[1]}">${next[0]}</button>` : ""}
            ${row.group === "ready" ? '<button type="button" class="btn btn-outline-secondary btn-sm" id="careerAppliedMyself">I applied on their site</button>' : ""}
            ${link ? `<a class="btn btn-outline-secondary btn-sm" href="${e(link)}" target="_blank" rel="noopener noreferrer">Open the job post</a>` : ""}
            ${item.company ? `<button type="button" class="btn btn-link btn-sm" data-company-tool="careerSponsorTool" data-company="${e(item.company)}">US visa sponsor history</button>
            <button type="button" class="btn btn-link btn-sm" data-company-tool="careerGambitTool" data-company="${e(item.company)}">Pitch another role here</button>` : ""}
        </div>`;
}

function handleCareerDetailClick(event) {
    const step = event.target.closest("[data-step]");
    if (step) runCareerStep(step.dataset.step);
    if (event.target.closest("#careerAppliedMyself")) changeCareerApplication(careerOpenApplication, {stage: "applied"});
}

function changeCareerApplication(item, change, said = "Saved.") {
    return Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/application/`, {method: "POST", body: JSON.stringify({...change, revision: item.updated_at})})
        .then(data => {
            renderCareerOutcomeForm(data.opportunity);
            showCareerFeedback("careerApplicationFeedback", said, "success");
        })
        .catch(error => showCareerFeedback("careerApplicationFeedback", error.message, "danger"));
}

function renderCareerApplication(item) {
    const target = document.getElementById("careerApplicationPanel");
    if (!item) { target.replaceChildren(); return; }
    const app = item.application || {}, follow = app.follow_up || {}, fresh = item.match_freshness || {};
    const history = (app.history || []).map(step => `<li>${Alfred.escapeHtml(careerStageLabel(step.stage))} on ${Alfred.escapeHtml(step.on)}${CAREER_CLOSE_REASONS[step.reason] ? ` (${CAREER_CLOSE_REASONS[step.reason]})` : ""}</li>`).join("");
    const sent = (app.follow_ups || []).map(step => `<li>Follow-up sent on ${Alfred.escapeHtml(step.on)} (${Alfred.escapeHtml(careerStageLabel(step.stage))})</li>`).join("");
    const skills = (label, list) => list?.length ? `<div>${label}: ${Alfred.escapeHtml(list.join(", "))}</div>` : "";
    const freshness = fresh.status === "stale"
        ? `<div class="alert alert-warning small" id="careerMatchStale"><strong>This match used an older resume.</strong> ${Alfred.escapeHtml((fresh.reasons || []).join(" "))}
             <div>Compared: ${Alfred.escapeHtml(fresh.used_label || "the resume saved with this match")} (used by this match) with ${Alfred.escapeHtml(fresh.current_label || "your current resume")} (current).</div>
             ${skills("Skills added since", fresh.added_skills)}${skills("Skills removed since", fresh.removed_skills)}
             ${fresh.affected?.length ? `<div>Saved decisions based on the old match: ${Alfred.escapeHtml(fresh.affected.join(", "))}. A re-check archives them; run triage again afterwards.</div>` : ""}
             ${fresh.can_recheck ? `<button class="btn btn-outline-secondary btn-sm mt-2" type="button" id="careerMatchRecheck">Re-check with my current resume</button>` : "Run the job match again before relying on its fit."}</div>`
        : (fresh.status === "current" ? `<p class="small muted" id="careerMatchCurrent">This match uses your current resume.</p>` : "");
    // Notes typed but not saved survive the redraw after another change to the same application.
    const typed = [...target.querySelectorAll("#careerDetailsForm[data-id] [name]")].filter(field => field.form.dataset.id === String(item.id) && field.value !== field.defaultValue)
        .map(field => [field.name, field.value]);
    const field = (name, label, value, extra = "") => `<div class="col-md-6"><label class="form-label small mb-1" for="careerDetails-${name}">${label}</label>
        <input class="form-control form-control-sm" id="careerDetails-${name}" name="${name}" value="${Alfred.escapeHtml(value || "")}" ${extra}></div>`;
    target.innerHTML = `
        <div class="surface-card p-3 mb-3" id="careerApplication">
            <h4 class="h6">Application progress</h4>
            ${freshness}
            <div class="row g-2 align-items-end">
                <div class="col-md-5"><label class="form-label small" for="careerApplicationStage">Stage</label>
                    <select class="form-select form-select-sm" id="careerApplicationStage">${CAREER_STAGES.map(stage => `<option value="${stage}">${careerStageLabel(stage)}</option>`).join("")}</select></div>
                <div class="col-md-4"><label class="form-label small" for="careerApplicationDate">Date</label>
                    <input class="form-control form-control-sm" id="careerApplicationDate" type="date"></div>
                <div class="col-md-5 order-md-last" id="careerCloseReasonBox" hidden><label class="form-label small" for="careerCloseReason">Why (optional)</label>
                    <select class="form-select form-select-sm" id="careerCloseReason"><option value="">No reason</option>${Object.entries(CAREER_CLOSE_REASONS).map(([id, label]) => `<option value="${id}">${label}</option>`).join("")}</select></div>
                <div class="col-md-3"><button class="btn btn-outline-primary btn-sm w-100" type="button" id="careerApplicationSave" ${follow.status === 'unavailable' ? 'disabled aria-describedby="careerApplicationFollowUp"' : ''}>Save stage</button></div>
            </div>
            <p class="small mt-2 mb-1" id="careerApplicationFollowUp">Current stage: <strong>${Alfred.escapeHtml(careerStageLabel(app.stage))}</strong>. ${Alfred.escapeHtml(follow.detail || "")}</p>
            ${["due", "upcoming"].includes(follow.status) ? `<button class="btn btn-outline-secondary btn-sm" type="button" id="careerFollowUpSent">I sent a follow-up today</button>` : ""}
            ${history || sent ? `<details class="small mt-2"><summary>History</summary><ul class="mb-0">${history}${sent}</ul></details>` : ""}
            <form class="row g-2 mt-1 mb-2" id="careerDetailsForm" data-id="${item.id}">
                <div class="col-12"><label class="form-label small mb-1" for="careerNotes">Your notes</label>
                    <textarea class="form-control form-control-sm" id="careerNotes" name="notes" rows="2" maxlength="4000">${Alfred.escapeHtml(item.owner_notes || "")}</textarea></div>
                <div class="col-12"><details class="small" id="careerDetailsFix"><summary>Correct the company, role, place or link</summary><div class="row g-2 mt-1">
                    ${field("company", "Company", item.company, 'maxlength="180"')}${field("job_title", "Role", item.job_title, 'maxlength="180"')}
                    ${field("location", "Place", item.location, 'maxlength="180"')}${field("job_url", "Job link", item.job_url, 'type="url" maxlength="2000"')}</div></details></div>
                <div class="col-12"><button class="btn btn-outline-primary btn-sm" type="submit">Save notes and details</button></div>
            </form>
            <button class="btn btn-outline-secondary btn-sm mt-2" type="button" id="careerHistoryReviewOpen">Review retained history${follow.status === 'unavailable' ? ' and recovery' : ''}</button>
            <button class="btn btn-outline-danger btn-sm mt-2" type="button" id="careerJobDelete">Delete this opportunity</button>
            <div id="careerHistoryReviewHost"></div>
            <div id="careerApplicationFeedback" class="d-none alert mt-2 mb-0" role="status" aria-live="polite"></div>
        </div>`;
    const stage = document.getElementById("careerApplicationStage"), why = document.getElementById("careerCloseReason"), form = document.getElementById("careerDetailsForm");
    if (app.stage) stage.value = app.stage;
    const closing = () => { document.getElementById("careerCloseReasonBox").hidden = !["rejected", "discarded"].includes(stage.value); };
    stage.addEventListener("change", closing); closing();
    why.value = (app.history || []).at(-1)?.reason || "";
    typed.forEach(([name, value]) => { form.elements[name].value = value; });
    form.addEventListener("submit", event => {
        event.preventDefault();
        // Only what was changed is sent: a posting's old http:// link is left alone.
        const changed = Object.fromEntries([...form.querySelectorAll("[name]")].filter(input => input.value !== input.defaultValue).map(input => [input.name, input.value]));
        if (!Object.keys(changed).length) { showCareerFeedback("careerApplicationFeedback", "Nothing to save: you have not changed anything.", "info"); return; }
        event.submitter.disabled = true;
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/`, {method: "PATCH", body: JSON.stringify({...changed, revision: item.updated_at})})
            .then(data => {
                form.reset();
                renderCareerOutcomeForm(data.opportunity);
                showCareerFeedback("careerApplicationFeedback", "Notes and details saved.", "success");
            })
            .catch(error => { event.submitter.disabled = false; showCareerFeedback("careerApplicationFeedback", error.message, "danger"); });
    });
    const send = change => changeCareerApplication(item, change);
    document.getElementById("careerApplicationSave").addEventListener("click", () => {
        const on = document.getElementById("careerApplicationDate").value;
        send({stage: stage.value, ...(on ? {on} : {}), ...(why.value && why.offsetParent ? {reason: why.value} : {})});
    });
    document.getElementById("careerFollowUpSent")?.addEventListener("click", () => send({follow_up_sent: true}));
    document.getElementById("careerMatchRecheck")?.addEventListener("click", event => {
        const button = event.currentTarget;
        button.disabled = true;
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/recheck-match/`, {method: "POST", body: JSON.stringify({revision: item.updated_at})})
            .then(data => {
                renderCareerOutcomeForm(data.opportunity);
                showCareerFeedback("careerApplicationFeedback", `Re-checked with your current resume. ${data.opportunity.summary} The earlier result is archived.`, "success");
            })
            .catch(error => {
                button.disabled = false;
                showCareerFeedback("careerApplicationFeedback", error.message, "danger");
            });
    });
    document.getElementById("careerJobDelete").addEventListener("click", event => {
        if (!window.confirm("Delete this opportunity? Its job match, interview notes, outcome and application history are removed. This cannot be undone.")) return;
        const button = event.currentTarget;
        button.disabled = true;
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/`, {method: "DELETE"})
            .then(closeCareerApplication)
            .then(() => showCareerFeedback("careerOutcomeListFeedback", "Opportunity deleted.", "success"))
            .catch(error => { button.disabled = false; showCareerFeedback("careerApplicationFeedback", error.message, "danger"); });
    });
    document.getElementById('careerHistoryReviewOpen').addEventListener('click', () => {
        const host = document.getElementById('careerHistoryReviewHost');
        if (host.childElementCount) { host.hidden = !host.hidden; return; }
        renderCareerHistoryReview(item, host);
    });
}

function renderCareerHistoryReview(item, host) {
    const panel = document.createElement('section'); panel.className='border rounded p-3 mt-3';
    panel.setAttribute('aria-label','Retained timeline review'); host.append(panel);
    panel.innerHTML=`<h5 class="h6">Retained application history</h5>
        <button type="button" class="btn btn-outline-secondary btn-sm mb-2" data-reload>Reload retained history</button>
        <p role="status" class="small" data-feedback>Loading private history…</p>
        <details><summary>Current recorded source</summary><pre class="text-wrap" style="overflow-wrap:anywhere" data-source></pre></details>
        <details><summary>Prior retained timelines</summary><pre class="text-wrap" style="overflow-wrap:anywhere" data-archives></pre></details>
        <form data-recovery hidden class="mt-3">
            <p class="small">Review a new timeline using a stage and date you confirm. The exact prior history stays retained.
            Earlier follow-ups remain in that archive and do not count in the new timeline. Nothing is sent to employers.</p>
            <label class="form-label" for="careerRecoveryStage">Reviewed stage</label>
            <select class="form-select mb-2" id="careerRecoveryStage" required><option value="">Choose a stage</option>${CAREER_STAGES.map(stage=>`<option value="${stage}">${careerStageLabel(stage)}</option>`).join('')}</select>
            <label class="form-label" for="careerRecoveryDate">Reviewed stage date</label>
            <input class="form-control mb-2" id="careerRecoveryDate" type="date" required>
            <button class="btn btn-outline-primary" type="submit">Preview recovery</button>
        </form>
        <section data-proposal hidden class="mt-3" aria-label="Recovery awaiting confirmation">
            <p class="small" data-summary></p>
            <button type="button" class="btn btn-primary" data-confirm>Confirm recovery and retain original</button>
            <button type="button" class="btn btn-outline-secondary" data-cancel>Cancel review</button>
        </section>`;
    const url=`/api/career/job-analyses/${item.id}/history-review/`, form=panel.querySelector('form');
    const feedback=panel.querySelector('[data-feedback]'), card=panel.querySelector('[data-proposal]');
    let source=null, proposal=null, pending=false, focusAfter=null;
    const post=body=>Alfred.fetchJSON(url,{method:'POST',body:JSON.stringify(body)});
    function controls() {
        panel.setAttribute('aria-busy',String(pending));
        panel.querySelectorAll('button').forEach(button=>button.disabled=pending);
        form.querySelectorAll('input,select,button').forEach(control=>control.disabled=pending||Boolean(proposal));
    }
    async function run(work) {
        if(pending) return;
        pending=true; controls();
        try { await work(); }
        catch(error) {
            if(!panel.isConnected) return;
            if([401,403].includes(error.status)) { panel.replaceChildren(document.createTextNode('Sign in again before viewing private history.')); return; }
            feedback.textContent=`${error.message} Your reviewed values are kept on this page; retry the same card or reload retained history.`;
        } finally {
            pending=false;
            if(panel.isConnected) { controls(); if(focusAfter?.isConnected) focusAfter.focus(); }
            focusAfter=null;
        }
    }
    async function load() {
        if(proposal) { await post({mode:'cancel',proposal_id:proposal.proposal_id}); proposal=null; }
        const data=await Alfred.fetchJSON(url);
        if(!panel.isConnected) return;
        source=data; card.hidden=true; form.hidden=!data.can_recover;
        panel.querySelector('[data-source]').textContent=JSON.stringify(data.application,null,2);
        panel.querySelector('[data-archives]').textContent=JSON.stringify(data.recoveries,null,2);
        feedback.textContent=data.can_recover ? 'Review an explicit stage and date. Preview does not change the current timeline.'
            : 'Retained history is available above. Recovery is unavailable for a valid timeline or when review bounds are reached.';
    }
    panel.querySelector('[data-reload]').addEventListener('click',()=>run(load));
    form.addEventListener('submit',event=>{
        event.preventDefault();
        const fields={stage:panel.querySelector('#careerRecoveryStage').value,on:panel.querySelector('#careerRecoveryDate').value};
        run(async()=>{
            const data=await post({mode:'preview',revision:source.revision,fields});
            if(!panel.isConnected) return;
            proposal=data; card.hidden=false;
            panel.querySelector('[data-summary]').textContent=`${careerStageLabel(data.fields.stage)} from ${data.fields.on}. ${data.detail} Review expires ${new Date(data.expires_at).toLocaleString()}.`;
            feedback.textContent='Preview ready. No timeline change until you confirm.';
            focusAfter=panel.querySelector('[data-confirm]');
        });
    });
    panel.querySelector('[data-cancel]').addEventListener('click',()=>run(async()=>{
        await post({mode:'cancel',proposal_id:proposal.proposal_id});
        if(!panel.isConnected) return;
        proposal=null; card.hidden=true; feedback.textContent='Review cancelled. The original timeline was not changed.';
        focusAfter=form.querySelector('button[type=submit]');
    }));
    panel.querySelector('[data-confirm]').addEventListener('click',()=>run(async()=>{
        await post({mode:'confirm',proposal_id:proposal.proposal_id,fields:proposal.fields,confirmed:true});
        if(!panel.isConnected) return;
        await openCareerApplication(item.id);
        showCareerFeedback('careerApplicationFeedback','Recovery saved. The original history is retained.','success');
    }));
    run(load);
}

function renderCareerInterviewPrep(item) {
    const target = document.getElementById("careerInterviewPrepPanel");
    const prep = item?.interview_prep;
    if (!prep) { target.replaceChildren(); return; }
    if (!prep.available) {
        target.innerHTML = `<details class="surface-card p-3 mb-3" id="careerInterviewPrep"><summary class="fw-semibold">Interview preparation</summary>
            <p class="small muted mt-2" id="careerInterviewPrepUnavailable">${Alfred.escapeHtml(prep.reason)}</p><div id="careerInterviewNotes"></div></details>`;
        renderCareerInterviewNotes(item, document.getElementById("careerInterviewNotes"));
        return;
    }
    const list = (items, render) => items.length ? `<ul class="small mb-3">${items.map(render).join("")}</ul>` : `<p class="small muted">None from this match.</p>`;
    const skill = entry => `<li><strong>${Alfred.escapeHtml(entry.skill)}</strong>: ${Alfred.escapeHtml(entry.prompt)}</li>`;
    target.innerHTML = `
        <details class="surface-card p-3 mb-3" id="careerInterviewPrep">
            <summary class="fw-semibold">Interview preparation</summary>
            <p class="small muted mt-2">${Alfred.escapeHtml(prep.basis)}</p>
            <h4 class="h6">Show your matched skills</h4>${list(prep.prove, skill)}
            <h4 class="h6">Prepare for gaps</h4>${list(prep.gaps, skill)}
            <h4 class="h6">General practice</h4>${list(prep.general, text => `<li>${Alfred.escapeHtml(text)}</li>`)}
            <div id="careerInterviewNotes"></div>
        </details>`;
    renderCareerInterviewNotes(item, document.getElementById("careerInterviewNotes"));
}

// Career Ops workflows (career-ops 775861b, MIT): triage, evaluation, CV-grounded drafts and offer reading. Email goes only after the owner reviews it and presses Send.
let careerTriageBrief;
const careerList = value => (value || []).join(", ");
const careerSplit = value => value.split(",").map(part => part.trim()).filter(Boolean);

function renderCareerApplicationKit(item) {
    const target = document.getElementById("careerApplicationKitPanel");
    if (!item) { target.replaceChildren(); return; }
    const triage = item.triage;
    const dims = triage ? (triage.dimensions || []).map(dim => `<li>${Alfred.escapeHtml(dim.key.replace("_", " "))}: ${dim.score === null ? "left out" : `${dim.score}/5`} (weight ${Math.round(dim.weight * 100)}%). ${Alfred.escapeHtml(dim.reason)}</li>`).join("") : "";
    const field = (id, label, help = "") => `<div class="col-md-6"><label class="form-label small" for="${id}">${label}</label><input class="form-control form-control-sm" id="${id}" ${help ? `aria-describedby="${id}Help"` : ""}>${help ? `<div class="form-text" id="${id}Help">${help}</div>` : ""}</div>`;
    target.innerHTML = `
        <details class="surface-card p-3 mb-3" id="careerKit">
            <summary class="fw-semibold">Application kit</summary>
            <p class="small muted mt-2">Built only from your CV and this saved job match. ALFRED sends an email only after you review that exact email and press Send; it never submits job-board forms.</p>
            <h4 class="h6">Triage</h4>
            <div id="careerTriageResult" role="status">${triage ? `<p class="small mb-1"><strong>${triage.score === null ? "Not scored" : `${triage.score}/5`} · ${Alfred.escapeHtml(triage.verdict)}</strong> on ${Alfred.escapeHtml(triage.scored_on)}. ${Alfred.escapeHtml(triage.reason || "")}</p><ul class="small">${dims}</ul><p class="small muted">${Alfred.escapeHtml(triage.basis)}</p>` : `<p class="small muted">Not triaged yet.</p>`}</div>
            <form id="careerTriageForm" class="row g-2 mb-3">
                ${field("careerTriageRoles", "Target roles", "Comma separated. Empty uses your profile role.")}
                ${field("careerTriageLocations", "Locations you accept", "Comma separated.")}
                ${field("careerTriageFloor", "Yearly pay floor")}
                ${field("careerTriageCurrency", "Pay floor currency", "Three letters, such as INR. Pay in another currency is left out, never converted.")}
                ${field("careerTriageDq", "Hard disqualifiers", "Phrases in a job description that rule it out, comma separated.")}
                ${field("careerTriageFlags", "Red flags", "Phrases that lower the score by 0.5 each.")}
                ${field("careerTriagePriority", "Priority companies", "Always pass, comma separated.")}
                <div class="col-md-6 d-flex align-items-end"><div class="form-check"><input class="form-check-input" type="checkbox" id="careerTriageRemote"><label class="form-check-label small" for="careerTriageRemote">Remote roles are fine for me</label></div></div>
                <div class="col-12 d-flex flex-wrap gap-2"><button class="btn btn-outline-primary btn-sm" type="submit" id="careerTriageScore">Score this opportunity</button>
                    <button class="btn btn-outline-secondary btn-sm" type="button" id="careerTriageBatch">Score all saved opportunities</button></div>
            </form>
            <div id="careerBatchResult" aria-live="polite"></div>
            <h4 class="h6">Drafts</h4>
            <div class="d-flex flex-wrap gap-2 align-items-end mb-2">
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitEvaluation">Full evaluation (A-G)</button>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitCv">Tailored CV</button>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitBullets">Improve CV bullets (local AI)</button>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitCover">Cover letter</button>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitForm" aria-controls="careerKitFormPanel" aria-expanded="false">Form answers (local AI)</button>
                <div><label class="form-label small mb-0" for="careerKitEmailKind">Email type</label>
                    <select class="form-select form-select-sm" id="careerKitEmailKind">
                        <option value="hr_application">Application to HR or a recruiter</option><option value="referral_request">Referral request</option>
                        <option value="cold_application">Speculative application</option><option value="follow_up">Follow-up on an application</option>
                        <option value="process_stuck">Application process broke</option><option value="confirmed_time_noshow">Missed confirmed call</option>
                        <option value="recruiter_reply">Reply to a recruiter's message</option></select></div>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitEmail">Email draft</button>
            </div>
            <div class="d-flex flex-wrap gap-2 align-items-end mb-2">
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitStillOpen">Still open?</button>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitAts">ATS check of my CV</button>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitNegotiation">Negotiation points</button>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitIdeas">Project ideas for my gaps</button>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitPlan" aria-controls="careerKitPlanPanel" aria-expanded="false">Interview prep plan</button>
                <div><label class="form-label small mb-0" for="careerKitNoteKind">LinkedIn note for</label>
                    <select class="form-select form-select-sm" id="careerKitNoteKind">
                        <option value="recruiter">Recruiter</option><option value="hiring_manager">Hiring manager</option><option value="peer">Someone on the team</option>
                        <option value="interviewer">Your interviewer</option><option value="former_colleague">A former colleague</option></select></div>
                <div><label class="form-label small mb-0" for="careerKitNoteName">Their first name</label>
                    <input class="form-control form-control-sm" id="careerKitNoteName" maxlength="40" autocomplete="off"></div>
                <div class="form-check mb-1"><input class="form-check-input" type="checkbox" id="careerKitNotePremium"><label class="form-check-label small" for="careerKitNotePremium">I have LinkedIn Premium</label></div>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerKitNote">LinkedIn note</button>
            </div>
            <form id="careerKitPlanPanel" class="row g-2 mb-2" hidden>
                <div class="col-md-4"><label class="form-label small" for="careerKitPlanAt">Interview date and time</label>
                    <input class="form-control form-control-sm" type="datetime-local" id="careerKitPlanAt"></div>
                <div class="col-md-8"><label class="form-label small" for="careerKitPlanIcs">Or paste the invite's .ics text (optional)</label>
                    <textarea class="form-control form-control-sm font-monospace" id="careerKitPlanIcs" rows="2" maxlength="200000" aria-describedby="careerKitPlanIcsHelp"></textarea>
                    <div class="form-text" id="careerKitPlanIcsHelp">Open the invite's .ics file in Notepad and paste it here. It is read once and not stored.</div></div>
                <div class="col-12"><button class="btn btn-outline-primary btn-sm" type="submit" id="careerKitPlanMake">Make my plan</button></div>
            </form>
            <form id="careerKitFormPanel" class="mb-2" hidden>
                <label class="form-label small" for="careerKitQuestions">The form's questions, one per line (optional)</label>
                <textarea class="form-control form-control-sm" id="careerKitQuestions" rows="3" maxlength="2400" aria-describedby="careerKitQuestionsHelp"></textarea>
                <div class="form-text" id="careerKitQuestionsHelp">Leave empty to answer the questions the posting itself asks, or else the usual ones: why this role, why this company, a relevant achievement, why you fit. Only for jobs that score 4.5 or more.</div>
                <button class="btn btn-outline-primary btn-sm mt-1" type="submit" id="careerKitFormDraft">Draft answers</button>
            </form>
            <div id="careerKitDraft" aria-live="polite"></div>
            <h4 class="h6 mt-3">Offer reading</h4>
            <form id="careerOfferForm" class="row g-2">
                <div class="col-12"><label class="form-label small" for="careerOfferText">Offer letter or contract text</label>
                    <textarea class="form-control form-control-sm" id="careerOfferText" rows="4" aria-describedby="careerOfferTextHelp"></textarea>
                    <div class="form-text" id="careerOfferTextHelp">Read on this computer only. It is not stored or sent anywhere.</div></div>
                ${field("careerOfferAmount", "Offered pay (optional)")}
                <div class="col-md-3"><label class="form-label small" for="careerOfferCurrency">Currency</label><input class="form-control form-control-sm" id="careerOfferCurrency" value="INR"></div>
                <div class="col-md-3"><label class="form-label small" for="careerOfferPeriod">Per</label><select class="form-select form-select-sm" id="careerOfferPeriod"><option>year</option><option>month</option><option>week</option><option>day</option><option>hour</option></select></div>
                <div class="col-12"><button class="btn btn-outline-secondary btn-sm" type="submit" id="careerOfferRead">Read offer</button></div>
            </form>
            <div id="careerOfferResult" class="mt-2" aria-live="polite"></div>
            <h4 class="h6 mt-3">All-in pay</h4>
            <form id="careerPayForm" aria-describedby="careerPayHelp">
                <p class="small muted mb-1" id="careerPayHelp">Yearly amounts in one currency. Leave a box empty for none. Not stored.</p>
                <table class="table table-sm small mb-1"><thead><tr><th scope="col">Part</th><th scope="col">This offer</th><th scope="col">Your current job</th></tr></thead><tbody>
                ${CAREER_PAY_PARTS.map(([key, label]) => `<tr><th scope="row" class="fw-normal">${label}</th>
                    <td><input class="form-control form-control-sm" id="careerPayOffer_${key}" inputmode="decimal" aria-label="${label}, this offer"></td>
                    <td><input class="form-control form-control-sm" id="careerPayCurrent_${key}" inputmode="decimal" aria-label="${label}, your current job"></td></tr>`).join("")}
                </tbody></table>
                <div class="d-flex gap-2 align-items-end"><div><label class="form-label small mb-0" for="careerPayCurrency">Currency</label>
                    <input class="form-control form-control-sm" id="careerPayCurrency" value="INR" maxlength="3"></div>
                    <button class="btn btn-outline-secondary btn-sm" type="submit" id="careerPayCompare">Compare</button></div>
            </form>
            <div id="careerPayResult" class="mt-2" aria-live="polite"></div>
            <div id="careerKitFeedback" class="d-none alert mt-2 mb-0" role="status" aria-live="polite"></div>
        </details>`;
    const setBrief = brief => {
        if (!brief) return;
        for (const [id, key] of [["careerTriageRoles", "target_roles"], ["careerTriageLocations", "locations"], ["careerTriageDq", "hard_dq"], ["careerTriageFlags", "red_flags"], ["careerTriagePriority", "priority_companies"]])
            document.getElementById(id).value = careerList(brief[key]);
        document.getElementById("careerTriageFloor").value = brief.pay_floor || "";
        document.getElementById("careerTriageCurrency").value = brief.pay_currency || "";
        document.getElementById("careerTriageRemote").checked = !!brief.remote_ok;
    };
    if (triage?.brief) setBrief(triage.brief);
    else if (careerTriageBrief !== undefined) setBrief(careerTriageBrief);
    else Alfred.fetchJSON("/api/career/triage-brief/").then(data => { careerTriageBrief = data.brief; if (document.getElementById("careerTriageForm")) setBrief(data.brief); }).catch(() => {});
    const fail = error => showCareerFeedback("careerKitFeedback", error.message, "danger");
    const brief = () => {
        const value = id => document.getElementById(id).value;
        return {target_roles: careerSplit(value("careerTriageRoles")), locations: careerSplit(value("careerTriageLocations")),
            hard_dq: careerSplit(value("careerTriageDq")), red_flags: careerSplit(value("careerTriageFlags")),
            priority_companies: careerSplit(value("careerTriagePriority")), pay_floor: value("careerTriageFloor").trim(),
            pay_currency: value("careerTriageCurrency").trim(), remote_ok: document.getElementById("careerTriageRemote").checked};
    };
    document.getElementById("careerTriageBatch").addEventListener("click", () => {
        Alfred.fetchJSON("/api/career/triage/batch/", {method: "POST", body: JSON.stringify({brief: brief()})}).then(data => {
            careerTriageBrief = brief();
            const rows = data.results.map(row => `<li>${Alfred.escapeHtml(row.title || "Untitled")}${row.company ? ` at ${Alfred.escapeHtml(row.company)}` : ""}: <strong>${row.score === null ? "not scored" : `${row.score}/5`} · ${Alfred.escapeHtml(row.verdict)}</strong>${row.saved ? "" : " (changed meanwhile; not saved)"}</li>`).join("");
            document.getElementById("careerBatchResult").innerHTML = `<div id="careerBatchList" class="small mb-3"><p class="mb-1">${data.results.length} scored, best first${data.skipped ? `; ${data.skipped} without a job match skipped` : ""}.</p><ol>${rows}</ol><p class="muted mb-0">${Alfred.escapeHtml(data.basis)}</p></div>`;
        }).catch(fail);
    });
    document.getElementById("careerTriageForm").addEventListener("submit", event => {
        event.preventDefault();
        const current = brief();
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/triage/`, {method: "POST", body: JSON.stringify({brief: current})}).then(data => {
            careerTriageBrief = current;
            renderCareerOutcomeForm(data.opportunity);
        }).catch(fail);
    });
    const showDraft = (data, extra = "") => {
        const host = document.getElementById("careerKitDraft");
        if (!data.available) { host.innerHTML = `<p class="small" role="status">${Alfred.escapeHtml(data.reason)}</p>`; return; }
        host.innerHTML = `${data.subject ? `<p class="small mb-1"><strong>Subject:</strong> <span id="careerKitSubject">${Alfred.escapeHtml(data.subject)}</span></p>` : ""}
            <label class="form-label small" for="careerKitText">Draft (select all and copy)</label>
            <textarea class="form-control form-control-sm font-monospace" id="careerKitText" rows="14" readonly></textarea>
            <ul class="small mt-2 mb-1">${data.notes.map(note => `<li>${Alfred.escapeHtml(note)}</li>`).join("")}</ul>${extra}`;
        document.getElementById("careerKitText").value = data.text;
    };
    const draft = (query, extra) => Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/kit/?${query}`).then(data => showDraft(data, extra)).catch(fail);
    const cvLinks = `<p class="small mb-0">Printable CV: <a id="careerKitPrint" href="/career/job-analyses/${item.id}/tailored-cv/" target="_blank" rel="noopener">plain</a> ·
        <a id="careerKitPrintStyled" href="/career/job-analyses/${item.id}/tailored-cv/?style=styled" target="_blank" rel="noopener">styled</a> ·
        <a id="careerKitTex" href="/career/job-analyses/${item.id}/tailored-cv/?format=tex">LaTeX (.tex)</a></p>`;
    document.getElementById("careerKitCv").addEventListener("click", () => draft("type=cv", cvLinks));
    document.getElementById("careerKitCover").addEventListener("click", () => draft("type=cover"));
    document.getElementById("careerKitEmail").addEventListener("click", () => {
        const kind = document.getElementById("careerKitEmailKind").value;
        const host = document.getElementById("careerEmailPanel");
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/kit/?type=email&kind=${encodeURIComponent(kind)}`).then(data => {
            if (careerOpenApplication?.id !== item.id) return;
            host.innerHTML = `<div class="surface-card mb-3">${data.available ? `<div id="careerSendPanel"></div><div id="careerRecruiterAsks"></div>
                <ul class="small mt-2 mb-0">${data.notes.map(note => `<li>${Alfred.escapeHtml(note)}</li>`).join("")}</ul>` : `<p class="small mb-0" role="status">${Alfred.escapeHtml(data.reason)}</p>`}</div>`;
            if (data.available) {
                renderCareerRecruiterAsks(data);
                renderCareerSendPanel(item, data, kind);
            }
            document.getElementById("careerDetailHead").scrollIntoView({block: "start"});
            document.getElementById("careerSendTo")?.focus({preventScroll: true});
        }).catch(error => showCareerFeedback("careerApplicationFeedback", error.message, "danger"));
    });
    document.getElementById("careerKitEvaluation").addEventListener("click", () => {
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/kit/?type=evaluation`).then(renderCareerEvaluation).catch(fail);
    });
    document.getElementById("careerKitBullets").addEventListener("click", event => {
        const button = event.currentTarget, host = document.getElementById("careerKitDraft");
        button.disabled = true;
        host.innerHTML = '<p class="small" role="status">Asking your local model. This can take a minute.</p>';
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/rewrite-bullets/`, {method: "POST", body: "{}"}).then(data => {
            host.innerHTML = `<div id="careerBullets"><p class="small muted">${Alfred.escapeHtml(data.basis)}</p><ol class="small">${data.results.map(row => `<li class="mb-2">
                <div><span class="muted">Your bullet:</span> ${Alfred.escapeHtml(row.original)}</div>
                ${row.accepted ? `<div><strong>Suggestion:</strong> ${Alfred.escapeHtml(row.suggestion)}</div>`
                    : `<div><strong>Kept your bullet.</strong> ${Alfred.escapeHtml(row.issues.join(" "))}</div>`}</li>`).join("")}</ol></div>`;
        }).catch(error => { host.replaceChildren(); fail(error); }).finally(() => { button.disabled = false; });
    });
    document.getElementById("careerKitForm").addEventListener("click", event => {
        const panel = document.getElementById("careerKitFormPanel");
        panel.hidden = !panel.hidden;
        event.currentTarget.setAttribute("aria-expanded", String(!panel.hidden));
        if (!panel.hidden) document.getElementById("careerKitQuestions").focus();
    });
    document.getElementById("careerKitFormPanel").addEventListener("submit", event => {
        event.preventDefault();
        const button = document.getElementById("careerKitFormDraft"), host = document.getElementById("careerKitDraft");
        button.disabled = true;
        host.innerHTML = '<p class="small" role="status">Asking your local model. This can take a minute or two.</p>';
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/form-answers/`, {method: "POST",
            body: JSON.stringify({questions: document.getElementById("careerKitQuestions").value})}).then(data => {
            if (!data.available) { host.innerHTML = `<p class="small" role="status">${Alfred.escapeHtml(data.reason)}</p>`; return; }
            host.innerHTML = `<div id="careerFormAnswers"><p class="small muted">${Alfred.escapeHtml(data.basis)}</p><ol class="small">${data.results.map((row, i) => `<li class="mb-2">
                <div class="fw-semibold">${Alfred.escapeHtml(row.question)}</div>
                ${row.accepted ? `<label class="visually-hidden" for="careerFormAnswer${i}">Draft answer</label>
                    <textarea class="form-control form-control-sm" id="careerFormAnswer${i}" rows="4" readonly></textarea>`
                    : `<div><strong>Withheld.</strong> ${Alfred.escapeHtml(row.issues.join(" "))} Write this one yourself.</div>`}</li>`).join("")}</ol></div>`;
            data.results.forEach((row, i) => { if (row.accepted) document.getElementById(`careerFormAnswer${i}`).value = row.answer; });
        }).catch(error => { host.replaceChildren(); fail(error); }).finally(() => { button.disabled = false; });
    });
    const kitHost = () => document.getElementById("careerKitDraft");
    const e = Alfred.escapeHtml;
    document.getElementById("careerKitStillOpen").addEventListener("click", event => {
        const button = event.currentTarget;
        button.disabled = true;
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/still-open/`, {method: "POST", body: "{}"}).then(data => {
            const label = {open: "Still open", closed: "Closed", unsure: "Not sure"}[data.status] || "Not sure";
            kitHost().innerHTML = `<div id="careerStillOpen" class="small" role="status"><strong>${label}.</strong> ${e(data.reason)}${data.quote ? ` <q>${e(data.quote)}</q>` : ""}
                ${data.changed_count ? `<p class="mb-1 mt-1">The posting has changed: ${data.changed_count} line${data.changed_count === 1 ? "" : "s"} you saved ${data.changed_count === 1 ? "is" : "are"} no longer there.</p><ul class="mb-0">${data.changed.map(line => `<li>${e(line)}</li>`).join("")}</ul>` : ""}</div>`;
        }).catch(fail).finally(() => { button.disabled = false; });
    });
    document.getElementById("careerKitAts").addEventListener("click", () => {
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/kit/?type=ats`).then(data => {
            if (!data.available) { kitHost().innerHTML = `<p class="small" role="status">${e(data.reason)}</p>`; return; }
            kitHost().innerHTML = `<div id="careerAtsCheck" class="small"><p><strong>ATS score: ${data.score}/100</strong> on what your CV's text can show.</p>
                <ul>${data.checks.map(c => `<li>${c.ok ? "Pass" : "Fix"}: ${e(c.detail)}</li>`).join("")}${data.issues.map(text => `<li>Check: ${e(text)}</li>`).join("")}</ul>
                <p class="mb-1">This job's keywords on your CV: ${e(data.keywords.covered.join(", ") || "none")}.</p>
                ${data.keywords.missing.length ? `<p class="mb-1">Not on your CV (add only if true): ${e(data.keywords.missing.join(", "))}.</p>` : ""}
                <p class="muted mb-0">${e(data.not_checked)} ${e(data.basis)}</p></div>`;
        }).catch(fail);
    });
    document.getElementById("careerKitNegotiation").addEventListener("click", () => {
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/kit/?type=negotiation`).then(data => {
            if (!data.available) { kitHost().innerHTML = `<p class="small" role="status">${e(data.reason)}</p>`; return; }
            kitHost().innerHTML = `<div id="careerNegotiation" class="small"><ul>${data.points.map(p => `<li class="mb-1"><strong>${e(p.when)}:</strong> “${e(p.say)}”</li>`).join("")}</ul>
                <p class="muted mb-0">${e(data.basis)}</p></div>`;
        }).catch(fail);
    });
    document.getElementById("careerKitIdeas").addEventListener("click", event => {
        const button = event.currentTarget;
        button.disabled = true;
        kitHost().innerHTML = '<p class="small" role="status">Your local AI is thinking of projects. This takes up to a minute.</p>';
        Alfred.fetchJSON("/api/career/tools/", {method: "POST", body: JSON.stringify({operation: "ideas", job: item.id})}).then(({result}) => {
            if (!result.available) { kitHost().innerHTML = `<p class="small" role="status">${e(result.reason)}</p>`; return; }
            kitHost().innerHTML = `<div id="careerIdeas" class="small"><ul>${result.ideas.map(i => `<li class="mb-1"><strong>${e(i.name)}</strong> (${e(i.skill)}, ${e(i.weeks)} week${i.weeks === 1 ? "" : "s"}, score ${e(i.score)} of 5): ${e(i.pitch)}</li>`).join("")}</ul>
                ${result.left_out.length ? `<p class="mb-1">No idea yet for: ${e(result.left_out.join(", "))}.</p>` : ""}<p class="muted mb-0">${e(result.basis)}</p></div>`;
        }).catch(error => { kitHost().innerHTML = ""; fail(error); }).finally(() => { button.disabled = false; });
    });
    document.getElementById("careerKitNote").addEventListener("click", () => {
        const query = new URLSearchParams({type: "linkedin", kind: document.getElementById("careerKitNoteKind").value,
            name: document.getElementById("careerKitNoteName").value, premium: document.getElementById("careerKitNotePremium").checked ? "1" : "0"});
        draft(query.toString());
    });
    document.getElementById("careerKitPlan").addEventListener("click", event => {
        const panel = document.getElementById("careerKitPlanPanel");
        panel.hidden = !panel.hidden;
        event.currentTarget.setAttribute("aria-expanded", String(!panel.hidden));
        if (!panel.hidden) document.getElementById("careerKitPlanAt").focus();
    });
    document.getElementById("careerKitPlanPanel").addEventListener("submit", event => {
        event.preventDefault();
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/prep-plan/`, {method: "POST", body: JSON.stringify({
            interview_at: document.getElementById("careerKitPlanAt").value, ics: document.getElementById("careerKitPlanIcs").value})}).then(data => {
            const when = iso => new Date(iso).toLocaleString([], {weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"});
            const invite = data.invite;
            kitHost().innerHTML = `<div id="careerPrepPlan" class="small">
                ${invite ? `<p class="mb-1"><strong>From the invite:</strong> ${e(invite.title || "Interview")}, ${e(when(invite.start))}${invite.minutes ? ` (${invite.minutes} minutes)` : ""}${invite.location ? `, ${e(invite.location)}` : ""}.
                    ${invite.attendees.length ? `With: ${e(invite.attendees.map(a => a.name + (a.optional ? " (optional)" : "")).join(", "))}.` : ""}</p>
                    ${invite.panel.length ? `<ul class="mb-1">${invite.panel.map(p => `<li><strong>${e(p.name)}</strong> (${e(p.title)}): expect ${e(p.asks)}.</li>`).join("")}</ul>` : ""}` : ""}
                <ol>${data.blocks.map(b => `<li><strong>${e(when(b.start))}, ${b.minutes} min:</strong> ${e(b.title)}. ${e(b.detail)}</li>`).join("")}</ol>
                <button class="btn btn-outline-secondary btn-sm" type="button" id="careerPrepPlanIcs">Download calendar file (.ics)</button>
                <p class="muted mb-0 mt-1">${e(data.basis)}</p></div>`;
            document.getElementById("careerPrepPlanIcs").addEventListener("click", () => {
                const link = document.createElement("a");
                link.href = URL.createObjectURL(new Blob([data.ics], {type: "text/calendar"}));
                link.download = "interview-prep.ics";
                link.click();
                setTimeout(() => URL.revokeObjectURL(link.href), 1000);
            });
        }).catch(fail);
    });
    document.getElementById("careerPayForm").addEventListener("submit", event => {
        event.preventDefault();
        const side = prefix => Object.fromEntries(CAREER_PAY_PARTS.map(([key]) => [key, document.getElementById(`${prefix}_${key}`).value.trim()]));
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/all-in-pay/`, {method: "POST", body: JSON.stringify({
            offer: side("careerPayOffer"), current: side("careerPayCurrent"), currency: document.getElementById("careerPayCurrency").value})}).then(data => {
            document.getElementById("careerPayResult").innerHTML = `<div id="careerPayTotals" class="small" role="status">
                <p class="mb-1"><strong>This offer:</strong> ${e(data.currency)} ${e(data.offer.total)} a year · <strong>Current job:</strong> ${e(data.currency)} ${e(data.current.total)} a year ·
                <strong>Difference:</strong> ${e(data.currency)} ${e(data.gap)}${data.gap_percent === null ? "" : ` (${e(data.gap_percent)}%)`}</p>
                <p class="muted mb-0">${e(data.basis)}</p></div>`;
        }).catch(fail);
    });
    document.getElementById("careerOfferForm").addEventListener("submit", event => {
        event.preventDefault();
        const amount = document.getElementById("careerOfferAmount").value.trim();
        const body = {offer_text: document.getElementById("careerOfferText").value,
            offered: amount ? {amount, currency: document.getElementById("careerOfferCurrency").value.trim(), period: document.getElementById("careerOfferPeriod").value} : null};
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/offer-prep/`, {method: "POST", body: JSON.stringify(body)}).then(data => {
            const list = (items, render) => items.length ? `<ul class="small">${items.map(render).join("")}</ul>` : `<p class="small muted">None.</p>`;
            const clause = entry => `<li><strong>${Alfred.escapeHtml(entry.label)}</strong>${entry.quotes.length ? `<ul>${entry.quotes.map(quote => `<li>"${Alfred.escapeHtml(quote)}"</li>`).join("")}</ul>` : ": not mentioned."}</li>`;
            const pay = row => `<li>${Alfred.escapeHtml(row.label)}: ${Alfred.escapeHtml(row.amount ? `${row.currency} ${row.amount}` : row.detail)}${row.gap ? ` · ${Alfred.escapeHtml(row.gap_label)}: ${Alfred.escapeHtml(row.currency)} ${Alfred.escapeHtml(row.gap)}` : ""}</li>`;
            document.getElementById("careerOfferResult").innerHTML = `<div id="careerOfferReport">
                <p class="small"><strong>${Alfred.escapeHtml(data.disclaimer)}</strong></p>
                <h5 class="h6">What the offer says</h5>${list(data.clause_walk, clause)}
                ${data.pay.length ? `<h5 class="h6">Pay</h5>${list(data.pay, pay)}` : ""}
                <h5 class="h6">Questions for your lawyer</h5>${list(data.lawyer_questions, text => `<li>${Alfred.escapeHtml(text)}</li>`)}
                <h5 class="h6">Items to raise with the employer</h5>${list(data.raise_with_employer, text => `<li>${Alfred.escapeHtml(text)}</li>`)}</div>`;
        }).catch(fail);
    });
}

const CAREER_MATCH_LABEL = {strong: "Strong", partial: "Partial", missing: "Missing"};
const CAREER_PAY_PARTS = [["base", "Base pay"], ["bonus", "Bonus"], ["retirement", "Employer retirement contribution"], ["health", "Employer health cover"],
    ["equity", "Equity per year"], ["other", "Other cash benefits"], ["commute", "Yearly commuting cost (taken away)"]];

function renderCareerEvaluation(report) {
    const host = document.getElementById("careerKitDraft");
    if (!report.available) { host.innerHTML = `<p class="small" role="status">${Alfred.escapeHtml(report.reason)}</p>`; return; }
    const e = Alfred.escapeHtml, list = items => items.length ? `<ul class="small">${items.map(text => `<li>${e(text)}</li>`).join("")}</ul>` : "";
    const verdict = report.verdict;
    host.innerHTML = `<article id="careerEvaluation" class="small" aria-label="Evaluation report">
        <p class="muted">${e(report.basis)}</p>
        <p><strong>Triage:</strong> ${e(verdict.verdict)}${verdict.score === null ? "" : ` (${verdict.score}/5)`}. ${e(verdict.reason || "")}</p>
        <h5 class="h6">A) ${e(report.A.title)}</h5>
        <dl class="row mb-2">${Object.entries(report.A.rows).map(([key, value]) => `<dt class="col-5 col-md-3">${e(key)}</dt><dd class="col-7 col-md-9 mb-1">${e(String(value))}</dd>`).join("")}</dl>
        <h5 class="h6">B) ${e(report.B.title)}</h5>
        <ol id="careerEvaluationRows">${report.B.rows.map(row => `<li class="mb-2"><strong>${e(row.requirement)}</strong> · ${e(row.band)} (${e(row.tier)}) · ${CAREER_MATCH_LABEL[row.match]}
            <div class="muted">Posting: ${e(row.jd_signal)}</div><div>${e(row.evidence)}</div></li>`).join("")}</ol>
        ${report.B.dropped ? `<p>+${report.B.dropped} lower-importance requirements not listed.</p>` : ""}
        ${report.B.gaps.length ? `<h6>Gaps to prepare</h6><ul>${report.B.gaps.map(gap => `<li><strong>${e(gap.requirement)}</strong>${gap.blocker ? " (blocker)" : ""}: ${e(gap.risk)} ${e(gap.mitigation)}</li>`).join("")}</ul>` : ""}
        <h5 class="h6">C) ${e(report.C.title)}</h5><p>${e(report.C.assessment)}</p>${list(report.C.plan)}
        <h5 class="h6">D) ${e(report.D.title)}</h5>${list(report.D.lines)}
        <h5 class="h6">E) ${e(report.E.title)}</h5>${list(report.E.steps)}
        ${report.E.lead_with.length ? `<p>Lead with: ${e(report.E.lead_with.join(", "))}</p>` : ""}${list(report.E.achievements.map(line => `Put first: ${line}`))}
        ${report.E.add_only_if_true.length ? `<p>Asked for but not on your CV (add only if true): ${e(report.E.add_only_if_true.join(", "))}</p>` : ""}
        <h5 class="h6">F) ${e(report.F.title)}</h5>${report.F.stories.length ? list(report.F.stories.map(story => `${story.prompt} Start from: ${story.seed}`)) : "<p>No critical or high requirement to prepare for.</p>"}
        <h5 class="h6">G) ${e(report.G.title)}</h5><p>Assessment: ${e(report.G.assessment)}.</p>${list([...report.G.signals, ...report.G.concerns.map(line => `Concern: ${line}`), ...(report.G.notes || []).map(line => `Good to know: ${line}`)])}
        <button class="btn btn-outline-secondary btn-sm" type="button" id="careerEvaluationDownload">Download report (.md)</button>
    </article>`;
    document.getElementById("careerEvaluationDownload").addEventListener("click", () => {
        const link = document.createElement("a");
        link.href = URL.createObjectURL(new Blob([report.markdown], {type: "text/markdown"}));
        link.download = "job-evaluation.md";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });
}

function renderCareerRecruiterAsks(data) {
    const host = document.getElementById("careerRecruiterAsks");
    const asks = data.asks || [], withheld = data.withheld || [];
    if (!asks.length && !withheld.length) { host.replaceChildren(); return; }
    const quote = row => `<li><strong>${Alfred.escapeHtml(row.label)}</strong>: <q>${Alfred.escapeHtml(row.quote)}</q></li>`;
    host.innerHTML = `${asks.length ? `<h4 class="h6 mt-2">What the recruiter asked</h4><ul class="small" id="careerRecruiterAskList">${asks.map(quote).join("")}</ul>` : ""}
        ${withheld.length ? `<div class="alert alert-warning small" role="alert" id="careerRecruiterWithheld"><strong>Do not send these by email.</strong> The message asks for:
            <ul class="mb-0">${withheld.map(quote).join("")}</ul></div>` : ""}`;
}

function renderCareerSendPanel(item, data, kind) {
    const host = document.getElementById("careerSendPanel");
    const attachDefault = data.attach_cv_suggested ?? ["hr_application", "cold_application", "process_stuck"].includes(kind);
    host.innerHTML = `<form id="careerSendForm">
        <h3 class="h6 fw-bold">${Alfred.escapeHtml(data.label)}: read, edit and approve</h3>
        <p class="small muted">Edit it here, review it, then press Send. Nothing goes until you do; any change needs a new review.</p>
        <div class="row g-2">
            <div class="col-md-6"><label class="form-label small" for="careerSendTo">To</label><input class="form-control form-control-sm" id="careerSendTo" type="email" autocomplete="off"></div>
            <div class="col-md-6"><label class="form-label small" for="careerSendSubject">Subject</label><input class="form-control form-control-sm" id="careerSendSubject"></div>
            <div class="col-12"><label class="form-label small" for="careerSendBody">Email</label><textarea class="form-control form-control-sm" id="careerSendBody" rows="10"></textarea></div>
            <div class="col-12"><div class="form-check"><input class="form-check-input" type="checkbox" id="careerSendAttach" ${attachDefault ? "checked" : ""}><label class="form-check-label small" for="careerSendAttach">Attach my uploaded CV</label></div></div>
            <div class="col-12"><button class="btn btn-outline-primary btn-sm" type="submit" id="careerSendReview">Review before sending</button></div>
        </div>
        <div id="careerSendReviewResult" class="mt-2" aria-live="polite"></div>
    </form>`;
    document.getElementById("careerSendSubject").value = data.subject || "";
    document.getElementById("careerSendBody").value = data.text || "";
    const fields = () => ({to: document.getElementById("careerSendTo").value, subject: document.getElementById("careerSendSubject").value,
        body: document.getElementById("careerSendBody").value, attach_cv: document.getElementById("careerSendAttach").checked});
    const result = document.getElementById("careerSendReviewResult");
    const form = document.getElementById("careerSendForm");
    const edited = event => { if (!result.contains(event.target)) result.replaceChildren(); };
    form.addEventListener("input", edited);
    form.addEventListener("change", edited);
    form.addEventListener("submit", event => {
        event.preventDefault();
        const reviewed = fields();
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/email/review/`, {method: "POST", body: JSON.stringify(reviewed)}).then(review => {
            const e = Alfred.escapeHtml;
            const files = review.attachments.length ? review.attachments.map(file => `${e(file.name)} (${Math.ceil(file.bytes / 1024)} KB)`).join(", ") : "none";
            result.innerHTML = `<div id="careerSendManifest" class="small surface-card p-2">
                <p class="mb-1"><strong>From:</strong> ${e(review.from || "not set")} · <strong>To:</strong> ${e(review.to || "not set")}</p>
                <p class="mb-1"><strong>Subject:</strong> ${e(review.subject)}</p><p class="mb-1"><strong>Attachments:</strong> ${files}</p>
                ${review.blockers.length ? `<p class="mb-1 text-danger"><strong>Fix before sending:</strong></p><ul>${review.blockers.map(text => `<li>${e(text)}</li>`).join("")}</ul>` : ""}
                ${review.warnings.length ? `<p class="mb-1"><strong>Check:</strong></p><ul>${review.warnings.map(text => `<li>${e(text)}</li>`).join("")}</ul>` : ""}
                ${review.ready && review.unconfirmed_send ? `<div class="form-check mb-2"><input class="form-check-input" type="checkbox" id="careerSendResend"><label class="form-check-label" for="careerSendResend">I checked my Sent folder and this email is not there</label></div>` : ""}
                ${review.ready ? `<button class="btn btn-primary btn-sm" type="button" id="careerSendNow">Send to ${e(review.to)}</button>` : ""}
                <p class="muted mb-0 mt-1">${e(review.note)}</p></div>`;
            if (!review.ready) return;
            document.getElementById("careerSendNow").addEventListener("click", event => {
                event.currentTarget.disabled = true;
                Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/email/send/`, {method: "POST",
                    body: JSON.stringify({...reviewed, confirmation: review.confirmation, confirm: true,
                        resend_unconfirmed: Boolean(document.getElementById("careerSendResend")?.checked)})}).then(sent => {
                    result.innerHTML = `<p class="small alert alert-success mb-0" id="careerSendDone" role="status">${sent.already_sent ? "Already sent earlier; not sent again." : "Sent"} to ${e(sent.sent.to)}.</p>`;
                    if (!sent.already_sent) recordCareerSend(item.id, kind);
                }).catch(error => {
                    const button = document.getElementById("careerSendNow");
                    if (button) button.disabled = false;
                    result.insertAdjacentHTML("beforeend", `<p class="small alert alert-danger mb-0 mt-2" role="alert">${e(error.message)}</p>`);
                });
            });
        }).catch(error => { result.innerHTML = `<p class="small alert alert-danger mb-0" role="alert">${Alfred.escapeHtml(error.message)}</p>`; });
    });
}

// The owner approved and sent this email, so the tracker moves with it: an application becomes Sent, a follow-up counts as sent.
function recordCareerSend(id, kind) {
    const show = item => {
        if (careerOpenApplication?.id !== id) return;
        Object.assign(careerOpenApplication, item);  // the open forms save against the newest version
        renderCareerDetailHead(careerOpenApplication);
        renderCareerApplication(careerOpenApplication);
    };
    Alfred.fetchJSON(`/api/career/job-analyses/${id}/`).then(item => {
        show(item);
        const stage = item.application?.stage;
        const change = ["hr_application", "cold_application"].includes(kind) && (!stage || stage === "evaluated") ? {stage: "applied"}
            : kind === "follow_up" && ["applied", "responded", "assessment", "interview"].includes(stage) ? {follow_up_sent: true} : null;
        if (!change) return null;
        return Alfred.fetchJSON(`/api/career/job-analyses/${id}/application/`, {method: "POST", body: JSON.stringify({...change, revision: item.updated_at})}).then(data => show(data.opportunity));
    }).catch(error => showCareerFeedback("careerApplicationFeedback", `The email was sent, but the stage was not updated: ${error.message}`, "warning"));
}

function loadCareerPatterns() {
    const target = document.getElementById("careerPatternsPanel");
    let place = "";
    try { place = localStorage.getItem("careerJurisdiction") || ""; } catch (_) { /* storage blocked: no place chosen */ }
    return Alfred.fetchJSON(`/api/career/patterns/?jurisdiction=${encodeURIComponent(place)}`).then(data => {
        const calibration = careerPaceHtml(data.pace) + careerCalibrationHtml(data.calibration) + careerGapsHtml(data.skill_gaps) + careerPlanCheckHtml() + careerTitlesHtml(data.titles) + careerRedFlagsHtml(data.red_flags);
        if (!data.available) { target.innerHTML = `<p class="small" id="careerPatternsUnavailable" role="status">${Alfred.escapeHtml(data.reason)}</p>${calibration}`; return; }
        const rows = (items, render) => items.map(render).join("");
        target.innerHTML = `<div class="surface-card p-3" id="careerPatterns">
            <p class="small muted">${Alfred.escapeHtml(data.basis)}</p>
            <p class="small">Sent: ${data.sent}. Moved forward: ${data.conversion_rate}% of sent. Of decided (${data.decided}): ${data.decided_rate === null ? "no decisions yet" : `${data.decided_rate}% positive`}.</p>
            <table class="table table-sm small"><caption>Stages you recorded</caption><thead><tr><th scope="col">Stage</th><th scope="col">Count</th><th scope="col">Share</th></tr></thead>
            <tbody>${rows(data.funnel, row => `<tr><td>${Alfred.escapeHtml(careerStageLabel(row.stage))}</td><td>${row.count}</td><td>${row.percent}%</td></tr>`)}</tbody></table>
            ${data.score_vs_outcome.length ? `<table class="table table-sm small"><caption>Triage score by outcome</caption><thead><tr><th scope="col">Outcome</th><th scope="col">Average</th><th scope="col">Range</th><th scope="col">Count</th></tr></thead>
            <tbody>${rows(data.score_vs_outcome, row => `<tr><td>${Alfred.escapeHtml(row.group)}</td><td>${row.average}/5</td><td>${row.min}-${row.max}</td><td>${row.count}</td></tr>`)}</tbody></table>` : ""}
            ${data.top_gaps.length ? `<p class="small mb-0">Skills most often missing where you were rejected or withdrew: ${Alfred.escapeHtml(data.top_gaps.map(gap => `${gap.skill} (${gap.count})`).join(", "))}.</p>` : ""}
        </div>${calibration}`;
    }).then(() => {
        bindCareerPlanCheck();
        document.getElementById("careerJurisdiction")?.addEventListener("change", event => {
            try { localStorage.setItem("careerJurisdiction", event.target.value); } catch (_) { /* not remembered */ }
            loadCareerPatterns();
        });
    }).catch(() => { target.innerHTML = '<p class="small" role="status">Patterns could not load. Try again.</p>'; });
}

document.addEventListener("submit", event => {
    if (event.target.id !== "careerStaleForm") return;
    event.preventDefault();
    const ids = [...event.target.querySelectorAll("input:checked")].map(box => box.value), status = document.getElementById("careerStaleStatus");
    if (!ids.length) { status.textContent = "Tick at least one."; return; }
    event.submitter.disabled = true;
    Promise.allSettled(ids.map(id => Alfred.fetchJSON(`/api/career/job-analyses/${id}/application/`, {method: "POST", body: JSON.stringify({stage: "discarded"})}))).then(results => {
        const failed = results.filter(r => r.status === "rejected").length;
        loadCareerTracker();
        return loadCareerPatterns().then(() => document.getElementById("careerPace")?.insertAdjacentHTML("afterbegin",
            `<p class="small mb-2" id="careerStaleDone" role="status">${failed ? `${failed} could not be changed. Try again.` : `${ids.length} marked as discarded.`}</p>`));
    });
});

function careerPaceHtml(pace) {
    if (!pace) return "";
    const e = Alfred.escapeHtml, row = r => `<li>${e(r.title)}${r.company ? ` at ${e(r.company)}` : ""}: quiet for ${r.days} days (since ${e(r.since)})</li>`;
    return `<div class="surface-card p-3 mt-2" id="careerPace"><h4 class="h6">How fast employers answer</h4>
        <ul class="small">${pace.hops.map(h => `<li>${e(h.label)}: ${h.median_days === null ? "no finished steps yet" : `median ${h.median_days} days over ${h.count}`}${h.still_waiting ? `; ${h.still_waiting} still waiting` : ""}</li>`).join("")}</ul>
        ${pace.silent_after_interview.length ? `<p class="small mb-1">No word for over ${pace.courtesy_days} days after an interview:</p><ul class="small">${pace.silent_after_interview.map(row).join("")}</ul>` : ""}
        ${pace.stale.length ? `<form id="careerStaleForm"><p class="small mb-1">Applied with no reply for over ${pace.stale_days} days. Tick the ones you have given up on:</p>
            <ul class="list-unstyled small mb-2" id="careerStale">${pace.stale.map(r => `<li class="form-check"><input class="form-check-input" type="checkbox" id="careerStale-${r.id}" value="${r.id}">
                <label class="form-check-label" for="careerStale-${r.id}">${e(r.title)}${r.company ? ` at ${e(r.company)}` : ""}: quiet for ${r.days} days</label></li>`).join("")}</ul>
            <button class="btn btn-outline-secondary btn-sm mb-2" type="submit">Mark ticked as discarded</button> <span class="small" id="careerStaleStatus" role="status"></span></form>` : ""}
        ${pace.closed_because.length ? `<p class="small mb-2" id="careerClosedBecause">Why you closed applications: ${pace.closed_because.map(r => `${e(r.reason)} (${r.jobs})`).join(", ")}.</p>` : ""}
        ${pace.skipped_for.length ? `<p class="small mb-2" id="careerSkippedFor">Of your last ${pace.skipped} discarded jobs, these skills were missing most: ${pace.skipped_for.map(s => `${e(s.skill)} (${s.jobs})`).join(", ")}.</p>` : ""}
        <p class="small muted mb-0">Medians use only finished steps; still-waiting ones are counted, not guessed. Only the ones you tick are changed.</p></div>`;
}

function careerCalibrationHtml(cal) {
    if (!cal) return "";
    const rows = cal.bands.map(band => `<tr><td>${Alfred.escapeHtml(band.band)}</td><td>${band.count}</td><td>${band.interviews}</td><td>${band.offers}</td>
        <td>${band.interview_rate === null ? "Too few" : `${band.interview_rate}%`}</td><td>${band.offer_rate === null ? "Too few" : `${band.offer_rate}%`}</td></tr>`).join("");
    return `<div class="surface-card p-3 mt-2" id="careerCalibration">
        <h4 class="h6">Does your triage score predict your outcomes?</h4>
        <p class="small" id="careerCalibrationVerdict"><strong>${Alfred.escapeHtml(cal.text)}</strong></p>
        <div class="table-responsive" role="region" tabindex="0" aria-label="Finished applications by triage score"><table class="table table-sm small"><caption>Finished applications by triage score (each band needs ${cal.minimum_per_band} for a rate)</caption>
        <thead><tr><th scope="col">Score</th><th scope="col">Finished</th><th scope="col">Interviews</th><th scope="col">Offers</th><th scope="col">Interview rate</th><th scope="col">Offer rate</th></tr></thead>
        <tbody>${rows}</tbody></table></div>
        <p class="small muted mb-0">Still waiting: ${cal.in_flight}. Finished without a triage score: ${cal.unscored}. ${Alfred.escapeHtml(cal.basis)}</p>
    </div>`;
}

function careerGapsHtml(gaps) {
    if (!gaps) return "";
    const body = !gaps.available ? `<p class="small mb-0" role="status">${Alfred.escapeHtml(gaps.reason)}</p>` : `
        <div class="table-responsive" role="region" tabindex="0" aria-label="Skills to learn"><table class="table table-sm small"><caption>Skills to learn, most pressing first (${gaps.low_fit} of ${gaps.scored} scored jobs were a low fit)</caption>
        <thead><tr><th scope="col">Tier</th><th scope="col">Skill</th><th scope="col">Missing in jobs</th><th scope="col">Of low-fit jobs</th><th scope="col">Weight</th><th scope="col">Find courses</th></tr></thead>
        <tbody>${gaps.gaps.map(gap => `<tr><td>${gap.tier}</td><td>${Alfred.escapeHtml(gap.skill)}</td><td>${gap.jobs}</td><td>${gap.low_fit_jobs}/${gaps.low_fit}</td><td>${gap.weight}</td><td>${careerCourseLinks(gap)}</td></tr>`).join("")}</tbody></table></div>
        ${gaps.already_on_cv.length ? `<p class="small">Already on your CV, so not counted: ${Alfred.escapeHtml(gaps.already_on_cv.join(", "))}.</p>` : ""}`;
    return `<div class="surface-card p-3 mt-2" id="careerSkillGaps"><h4 class="h6">What to learn next</h4>${body}<p class="small muted mb-0">${Alfred.escapeHtml(gaps.basis)}</p></div>`;
}

function careerCourseLinks(gap) {
    return gap.courses.map(link => `<a href="${Alfred.escapeHtml(link.url)}" target="_blank" rel="noopener noreferrer">${Alfred.escapeHtml(link.site)}<span class="visually-hidden"> courses for ${Alfred.escapeHtml(gap.skill)} (opens in a new tab)</span></a>`).join(" · ");
}

function careerPlanCheckHtml() {
    const rating = (id, label) => `<div class="col-6 col-md-3"><label class="form-label small" for="${id}">${label} (1-5)</label>
        <select class="form-select form-select-sm" id="${id}">${[1, 2, 3, 4, 5].map(n => `<option${n === 3 ? " selected" : ""}>${n}</option>`).join("")}</select></div>`;
    return `<div class="surface-card p-3 mt-2" id="careerPlanCheck"><h4 class="h6">Is a course or project worth your time?</h4>
        <form id="careerPlanForm" class="small"><div class="row g-2">
            <div class="col-md-3"><label class="form-label small" for="careerPlanKind">Check</label>
                <select class="form-select form-select-sm" id="careerPlanKind"><option value="training">A course or certification</option><option value="project">A portfolio project</option></select></div>
            <div class="col-md-5"><label class="form-label small" for="careerPlanName">Name</label><input class="form-control form-control-sm" id="careerPlanName" maxlength="120" required></div>
            <div class="col-md-4"><label class="form-label small" for="careerPlanWeeks">Weeks (to a first version for a project)</label><input class="form-control form-control-sm" id="careerPlanWeeks" type="number" min="1" max="52" value="4" required></div>
            <div class="col-12"><label class="form-label small" for="careerPlanSkills">Skills it covers, separated by commas</label><input class="form-control form-control-sm" id="careerPlanSkills" required></div>
        </div>
        <fieldset class="row g-2 mt-1" id="careerPlanTraining"><legend class="visually-hidden">Course details</legend>
            <div class="col-md-3"><label class="form-label small" for="careerPlanHours">Hours per week</label><input class="form-control form-control-sm" id="careerPlanHours" type="number" min="1" max="60" value="5"></div>
            <div class="col-md-9">${[["outdated", "Content may be out of date"], ["unknown_provider", "Provider is little known"], ["too_basic", "Too basic for me"]].map(([key, label]) =>
                `<div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" id="careerPlanRisk-${key}" value="${key}" data-plan-risk><label class="form-check-label" for="careerPlanRisk-${key}">${label}</label></div>`).join("")}
                <div class="form-check"><input class="form-check-input" type="checkbox" id="careerPlanDeliverable"><label class="form-check-label" for="careerPlanDeliverable">It ends with something I can show</label></div></div>
        </fieldset>
        <fieldset class="row g-2 mt-1" id="careerPlanProject" hidden><legend class="visually-hidden">Your project ratings</legend>
            ${rating("careerPlanUniqueness", "Uniqueness")}${rating("careerPlanDemo", "Demo ability")}${rating("careerPlanMetrics", "Metrics potential")}${rating("careerPlanStory", "Story potential")}
        </fieldset>
        <button class="btn btn-outline-secondary btn-sm mt-2" type="submit">Check</button></form>
        <div id="careerPlanResult" class="mt-2" aria-live="polite"></div></div>`;
}

function bindCareerPlanCheck() {
    const form = document.getElementById("careerPlanForm");
    if (!form) return;
    const value = id => document.getElementById(id).value;
    const kind = document.getElementById("careerPlanKind");
    kind.addEventListener("change", () => {
        document.getElementById("careerPlanTraining").hidden = kind.value !== "training";
        document.getElementById("careerPlanProject").hidden = kind.value !== "project";
    });
    form.addEventListener("submit", event => {
        event.preventDefault();
        const result = document.getElementById("careerPlanResult"), e = Alfred.escapeHtml;
        const body = {name: value("careerPlanName"), skills: value("careerPlanSkills"), weeks: value("careerPlanWeeks"),
            ...(kind.value === "training" ? {hours_per_week: value("careerPlanHours"), deliverable: document.getElementById("careerPlanDeliverable").checked,
                risks: [...form.querySelectorAll("[data-plan-risk]:checked")].map(box => box.value)}
                : {uniqueness: value("careerPlanUniqueness"), demo: value("careerPlanDemo"), metrics: value("careerPlanMetrics"), story: value("careerPlanStory")})};
        Alfred.fetchJSON(`/api/career/plan-check/${kind.value}/`, {method: "POST", body: JSON.stringify(body)}).then(data => {
            result.innerHTML = `<p class="mb-1" id="careerPlanVerdict"><strong>${e(data.verdict)}</strong>${data.total !== undefined ? ` (${data.total}/5)` : ""}${data.change ? `: ${e(data.change)}` : ""}</p>
                <div class="table-responsive" role="region" tabindex="0" aria-label="Check details"><table class="table table-sm small"><caption>${e(data.name)}</caption>
                <thead><tr><th scope="col">Part</th><th scope="col">Score</th><th scope="col">Why</th></tr></thead>
                <tbody>${data.dimensions.map(d => `<tr><td>${e(d.name)}${d.weight ? ` (${d.weight}%)` : ""}</td><td>${d.score}/5</td><td>${e(d.why)}</td></tr>`).join("")}</tbody></table></div>
                ${data.plan.length ? `<ol class="small ps-3 mb-1">${data.plan.map(step => `<li>${typeof step === "string" ? e(step) : `${e(step.focus)}: ${e(step.deliverable)}`}</li>`).join("")}</ol>` : ""}
                ${data.pack?.length ? `<p class="small mb-1"><strong>Interview pack:</strong> ${e(data.pack.join(" "))}</p>` : ""}
                ${data.instead && !["DO", "BUILD"].includes(data.verdict) ? `<p class="small mb-1">Instead: ${e(data.instead.skill)} (${e(data.instead.tier)}), ${careerCourseLinks(data.instead)}</p>` : ""}
                <p class="small muted mb-0">${e(data.basis)} ${e(data.gaps_note)}</p>`;
        }).catch(error => { result.innerHTML = `<p class="small alert alert-danger mb-0" role="alert">${e(error.message)}</p>`; });
    });
}

function careerTitlesHtml(titles) {
    if (!titles) return "";
    const rows = titles.suggestions.map(row => `<li class="mb-2"><strong>${Alfred.escapeHtml(row.title)}</strong>${row.company ? ` at ${Alfred.escapeHtml(row.company)}` : ""}${row.reached_interview ? " · reached an interview" : ""}${row.triage_score ? ` · triage ${row.triage_score}/5` : ""}
        <br><span class="muted">From your CV:</span> ${row.evidence.map(line => `"${Alfred.escapeHtml(line)}"`).join(" ")}</li>`).join("");
    return `<div class="surface-card p-3 mt-2" id="careerTitleSuggestions"><h4 class="h6">Titles you are not searching for</h4>
        <p class="small">Your target roles: ${titles.targets.length ? Alfred.escapeHtml(titles.targets.join(", ")) : "none set"}.</p>
        ${rows ? `<ul class="small ps-3">${rows}</ul>` : '<p class="small" role="status">No uncovered titles with CV evidence among your saved jobs.</p>'}
        <p class="small muted mb-0">${Alfred.escapeHtml(titles.basis)}</p></div>`;
}

function careerRedFlagsHtml(flags) {
    if (!flags) return "";
    const rows = flags.companies.map(row => `<tr><th scope="row">${Alfred.escapeHtml(row.company)}</th><td>${row.rounds} (${Alfred.escapeHtml(row.first)} to ${Alfred.escapeHtml(row.last)})</td>
        <td>${Alfred.escapeHtml(row.level)} (${row.score})</td><td>${row.signals.length ? Alfred.escapeHtml(row.signals.map(signal => `${signal.label.split(":")[0]} ${signal.rounds}/${row.rounds}${signal.pattern ? ", pattern" : ""}`).join("; ")) : "None marked"}</td></tr>`).join("");
    return `<div class="surface-card p-3 mt-2" id="careerRedFlags"><h4 class="h6">How companies interviewed you</h4>
        ${rows ? `<div class="table-responsive" role="region" tabindex="0" aria-label="Signals you marked"><table class="table table-sm small"><caption>Signals you marked in real rounds</caption><thead><tr><th scope="col">Company</th><th scope="col">Real rounds</th><th scope="col">Level</th><th scope="col">Signals</th></tr></thead><tbody>${rows}</tbody></table></div>`
            : '<p class="small" role="status">No real-interview debriefs or transcripts yet. Practice rounds are not counted.</p>'}
        <p class="small muted">${Alfred.escapeHtml(flags.basis)}</p>
        <label class="form-label small" for="careerJurisdiction">Check interviewer questions against the protected topics for</label>
        <select class="form-select form-select-sm mb-2" id="careerJurisdiction"><option value="">Not chosen</option>${Object.entries(flags.jurisdictions).map(([code, name]) => `<option value="${Alfred.escapeHtml(code)}"${code === flags.jurisdiction ? " selected" : ""}>${Alfred.escapeHtml(name)}</option>`).join("")}</select>
        ${careerQuestionFindingsHtml(flags.companies)}
        <p class="small muted">${Alfred.escapeHtml(flags.protected_basis)}</p>
        <p class="small muted mb-0">${Alfred.escapeHtml(flags.scope_pay_basis)}</p></div>`;
}

function careerQuestionFindingsHtml(companies) {
    const e = Alfred.escapeHtml;
    const when = item => `${e(item.on)}, ${e(item.round_type)}${item.role ? `, ${e(item.role)}` : ""}`;
    return companies.filter(row => row.observations.length || row.scope_pay.length).map(row => `<section class="small mb-2" id="careerQuestionFindings-${e(row.company.replace(/[^A-Za-z0-9]/g, ""))}">
        <h5 class="h6">${e(row.company)}</h5>
        ${row.observations.length ? `<ul class="ps-3 mb-1">${row.observations.map(item => `<li>${e(item.statement)} "${e(item.quote)}" (${when(item)})
            ${item.contexts.length ? `<br><span class="muted">Not counted, as it can be permissible: ${e(item.contexts.join(" "))}</span>` : ""}
            ${item.notes.length ? `<br><span class="muted">${e(item.notes.join(" "))}</span>` : ""}</li>`).join("")}</ul>` : ""}
        ${row.scope_pay.map(item => `<p class="mb-1">Posting labelled "${e(item.label)}" with pay "${e(item.pay)}"; asked about skills it never names (${when(item)}): ${item.off_posting.map(off => `${e(off.topic)} in "${e(off.quote)}"`).join("; ")}.</p>`).join("")}
    </section>`).join("");
}

function loadCareerStoryBank() {
    const target = document.getElementById("careerStoriesPanel");
    return Alfred.fetchJSON("/api/career/stories/").then(data => {
        const e = Alfred.escapeHtml, digest = data.digest;
        const week = digest && digest.rounds.length ? `<div class="surface-card p-3 mb-2" id="careerWeekDigest"><h4 class="h6">This week (${e(digest.from)} to ${e(digest.to)})</h4>
            <p class="small mb-1">${digest.interviews} interview round${digest.interviews === 1 ? "" : "s"} and ${digest.practice} practice round${digest.practice === 1 ? "" : "s"}.</p>
            <ul class="small mb-0">${digest.rounds.map(r => `<li>${e(r.on)} · ${e(r.kind)} (${e(r.round_type)}) · ${e(r.job)}${r.outcome ? ` · ${e(r.outcome)}` : ""}${r.gaps ? `<br><span class="muted">Gap noted: ${e(r.gaps)}</span>` : ""}</li>`).join("")}</ul></div>` : "";
        if (!data.stories.length) { target.innerHTML = `${week}<p class="small" id="careerStoriesEmpty" role="status">No stories yet. Add them under Interview preparation for a saved job.</p>`; return; }
        target.innerHTML = `${week}<div class="surface-card p-3" id="careerStoryBank"><p class="small muted">${e(data.basis)}</p>
            <form id="careerStoryMatchForm" class="d-flex flex-wrap gap-2 align-items-end mb-2">
                <div class="flex-grow-1"><label class="form-label small mb-0" for="careerStoryQuestion">Which story fits this question?</label>
                    <input class="form-control form-control-sm" id="careerStoryQuestion" maxlength="500" placeholder="Tell me about a time you handled a conflict"></div>
                <button class="btn btn-outline-secondary btn-sm" type="submit" id="careerStoryMatch">Find stories</button></form>
            <div id="careerStoryMatches" aria-live="polite"></div>${data.stories.map(careerStoryHtml).join("")}</div>`;
        document.getElementById("careerStoryMatchForm").addEventListener("submit", event => {
            event.preventDefault();
            const host = document.getElementById("careerStoryMatches");
            Alfred.fetchJSON(`/api/career/stories/?question=${encodeURIComponent(document.getElementById("careerStoryQuestion").value)}`).then(found => {
                host.innerHTML = found.matches.length ? `<ol class="small" id="careerStoryMatchList">${found.matches.map(m => `<li><strong>${e(m.title)}</strong> (${e(m.source)}) · shares: ${e(m.shared.join(", "))}</li>`).join("")}</ol>`
                    : '<p class="small" role="status">No story shares words with that question. Write one for it.</p>';
            }).catch(error => { host.innerHTML = `<p class="small" role="status">${e(error.message)}</p>`; });
        });
    }).catch(() => { target.innerHTML = '<p class="small" role="status">Stories could not load. Try again.</p>'; });
}

function careerStoryHtml(story) {
    const line = (label, value) => value ? `<p class="small mb-1"><strong>${label}:</strong> ${Alfred.escapeHtml(value)}</p>` : "";
    return `<article class="border-top pt-2 mt-2">
        <h5 class="h6 mb-1">${story.theme ? `[${Alfred.escapeHtml(story.theme)}] ` : ""}${Alfred.escapeHtml(story.title)}</h5>
        ${line("Written for", story.source)}${line("Situation", story.situation)}${line("Task", story.task)}${line("Action", story.action)}
        ${line("Result", story.result)}${line("Reflection", story.reflection)}${line("Best for questions about", story.best_for)}
        ${story.unverified_figures?.length ? `<p class="small mb-1"><strong>Not in your CV:</strong> ${Alfred.escapeHtml(story.unverified_figures.join(", "))}. Say these only if you can stand behind them.</p>` : ""}
    </article>`;
}

const CAREER_SIGNALS = {
    scope_ambiguity: "Scope ambiguity: no clear criteria for a good answer, or the role described in circles",
    defensive_closure: "Defensive closure: cut short or redirected after a complete answer",
    evaluator_gap: "Evaluator gap: the interviewer could not engage with a correct answer in your field",
    process: "Process: criteria contradicted between interviewers or changed mid-round",
};
const CAREER_RESEARCH_AXES = {products: "Products and technology", "recent-moves": "Recent moves (last 6 months)", culture: "How they work",
    challenges: "Likely challenges", competitors: "Competitors and differentiation", "your-angle": "Your angle"};
const CAREER_ROUNDS = {screen: "Screen", "hiring-manager": "Hiring manager", technical: "Technical", "system-design": "Design or case study",
    behavioral: "Behavioural", onsite: "Onsite", final: "Final", other: "Other"};

function careerSignalBoxes(prefix) {
    return `<fieldset class="col-12"><legend class="form-label small mb-1">What you noticed about how they interviewed (optional, real rounds only)</legend>
        ${Object.entries(CAREER_SIGNALS).map(([key, label]) => `<div class="form-check"><input class="form-check-input" type="checkbox" id="${prefix}-${key}" value="${key}" data-signal-box="${prefix}">
        <label class="form-check-label small" for="${prefix}-${key}">${label}</label></div>`).join("")}</fieldset>`;
}

function careerSessionHtml(session, index, removeButton) {
    const real = session.source === "debrief" || session.source === "manual";
    const turns = session.turns.map((turn, number) => `<li class="mb-2"><p class="small mb-1"><strong>Q:</strong> ${Alfred.escapeHtml(turn.question)}</p>
        ${turn.answer ? `<p class="small mb-1"><strong>Your answer:</strong> ${Alfred.escapeHtml(turn.answer)}</p>` : ""}
        ${turn.competency ? `<p class="small mb-1"><strong>Tests:</strong> ${Alfred.escapeHtml(turn.competency)}</p>` : ""}
        ${turn.rating ? `<p class="small mb-1"><strong>Your rating:</strong> ${Alfred.escapeHtml(turn.rating)}</p>` : ""}
        ${(turn.checks || []).length ? `<ul class="small mb-1" aria-label="Checks for answer ${number + 1}">${turn.checks.map(check => `<li>${Alfred.escapeHtml(check)}</li>`).join("")}</ul>` : ""}</li>`).join("");
    return `<article class="border-top pt-2 mt-2"><p class="small mb-1"><strong>${Alfred.escapeHtml(session.on)} · ${Alfred.escapeHtml(CAREER_ROUNDS[session.round_type] || session.round_type)} · ${real ? "Real interview" : "Practice"}</strong>${session.interviewer_role ? ` with ${Alfred.escapeHtml(session.interviewer_role)}` : ""}</p>
        ${session.stated_priorities.length ? `<p class="small mb-1"><strong>What they said the role needs:</strong> ${session.stated_priorities.map(item => `${Alfred.escapeHtml(item.speaker)}: "${Alfred.escapeHtml(item.quote)}"`).join("; ")}</p>` : ""}
        ${session.signals.length ? `<p class="small mb-1"><strong>You noticed:</strong> ${Alfred.escapeHtml(session.signals.map(key => CAREER_SIGNALS[key].split(":")[0]).join(", "))}</p>` : ""}
        <ol class="ps-3 mb-1">${turns}</ol>${removeButton("session", index)}</article>`;
}

function renderCareerInterviewNotes(item, host) {
    const notes = {stories: [], debriefs: [], research: [], sessions: [], ...(item.interview_notes || {})};
    const input = (id, label, type = "text") => `<div class="col-md-6"><label class="form-label small" for="${id}">${label}</label><input class="form-control form-control-sm" type="${type}" id="${id}"></div>`;
    const area = (id, label) => `<div class="col-12"><label class="form-label small" for="${id}">${label}</label><textarea class="form-control form-control-sm" rows="2" id="${id}"></textarea></div>`;
    const remove = (kind, index) => `<button class="btn btn-link btn-sm p-0" type="button" data-notes-remove="${kind}" data-index="${index}" aria-label="Remove ${kind} ${index + 1}">Remove</button>`;
    const debrief = (row, index) => `<article class="border-top pt-2 mt-2"><p class="small mb-1"><strong>${Alfred.escapeHtml(row.on)} · ${Alfred.escapeHtml(row.round_type)} · ${Alfred.escapeHtml(row.outcome)}</strong>${row.interviewer ? ` with ${Alfred.escapeHtml(row.interviewer)}` : ""}</p>
        ${[["Questions asked", row.questions], ["What went well", row.went_well], ["Gaps to close", row.gaps], ["Next steps", row.next_steps]].filter(pair => pair[1]).map(pair => `<p class="small mb-1"><strong>${pair[0]}:</strong> ${Alfred.escapeHtml(pair[1])}</p>`).join("")}
        ${(row.signals || []).length ? `<p class="small mb-1"><strong>You noticed:</strong> ${Alfred.escapeHtml(row.signals.map(key => CAREER_SIGNALS[key].split(":")[0]).join(", "))}</p>` : ""}${remove("debrief", index)}</article>`;
    const research = (row, index) => `<article class="border-top pt-2 mt-2"><p class="small mb-1"><strong>${Alfred.escapeHtml(CAREER_RESEARCH_AXES[row.axis] || row.axis)}</strong> · checked ${Alfred.escapeHtml(row.checked_on)}</p>
        <p class="small mb-1">${Alfred.escapeHtml(row.note)}</p>${row.source_url ? `<p class="small mb-1"><a href="${Alfred.escapeHtml(row.source_url)}" target="_blank" rel="noopener noreferrer">Source</a></p>` : ""}${remove("research", index)}</article>`;
    host.innerHTML = `
        <h4 class="h6 mt-3">Your stories for this job</h4>
        <p class="small muted">Situation, task, action, result and what you learned, in your own words. They also appear in your story bank.</p>
        <div id="careerStoryList">${notes.stories.length ? notes.stories.map((story, index) => careerStoryHtml(story) + remove("story", index)).join("") : '<p class="small muted">No stories yet.</p>'}</div>
        <details class="mt-2"><summary class="small">Add a story</summary>
            <form id="careerStoryForm" class="row g-2 mt-1">
                ${input("careerStoryTitle", "Title (required)")}${input("careerStoryTheme", "Theme, such as leadership")}
                ${area("careerStorySituation", "Situation")}${area("careerStoryTask", "Task")}${area("careerStoryAction", "What you did (required)")}
                ${area("careerStoryResult", "Result")}${area("careerStoryReflection", "What you learned")}${input("careerStoryBestFor", "Best for questions about")}
                <div class="col-12"><button class="btn btn-outline-secondary btn-sm" type="submit">Save story</button></div>
            </form>
        </details>
        <h4 class="h6 mt-3">Interview debriefs</h4>
        <div id="careerDebriefList">${notes.debriefs.length ? notes.debriefs.map(debrief).join("") : '<p class="small muted">No debriefs yet. Write one the same day, while you remember the questions.</p>'}</div>
        <details class="mt-2"><summary class="small">Add a debrief</summary>
            <form id="careerDebriefForm" class="row g-2 mt-1">
                ${input("careerDebriefOn", "Interview date", "date")}${input("careerDebriefInterviewer", "Interviewer and role")}
                <div class="col-md-6"><label class="form-label small" for="careerDebriefRound">Round</label><select class="form-select form-select-sm" id="careerDebriefRound">
                    <option value="screen">Screen</option><option value="hiring-manager">Hiring manager</option><option value="technical">Technical</option>
                    <option value="system-design">Design or case study</option><option value="behavioral">Behavioural</option><option value="onsite">Onsite</option><option value="final">Final</option><option value="other">Other</option></select></div>
                <div class="col-md-6"><label class="form-label small" for="careerDebriefOutcome">Outcome so far</label><select class="form-select form-select-sm" id="careerDebriefOutcome">
                    <option value="pending">Waiting</option><option value="moved-forward">Moved forward</option><option value="rejected">Rejected</option></select></div>
                ${area("careerDebriefQuestions", "Questions asked, one per line")}${area("careerDebriefWell", "What went well")}${area("careerDebriefGaps", "Gaps to close before the next round")}${area("careerDebriefNext", "Next steps they mentioned")}
                ${careerSignalBoxes("careerDebriefSignal")}
                <div class="col-12"><button class="btn btn-outline-secondary btn-sm" type="submit">Save debrief</button></div>
            </form>
        </details>
        <h4 class="h6 mt-3">Company research</h4>
        <p class="small muted">What you found about the company, each with the link you found it at. Your angle can be your own notes.</p>
        <div id="careerResearchList">${notes.research.length ? notes.research.map(research).join("") : '<p class="small muted">No research yet.</p>'}</div>
        <details class="mt-2"><summary class="small">Add research</summary>
            <button class="btn btn-link btn-sm px-0" type="button" id="careerResearchPromptLoad">Show a research checklist to copy</button>
            <div id="careerResearchPrompt"></div>
            <form id="careerResearchForm" class="row g-2 mt-1">
                <div class="col-md-6"><label class="form-label small" for="careerResearchAxis">Topic</label><select class="form-select form-select-sm" id="careerResearchAxis">
                    ${Object.entries(CAREER_RESEARCH_AXES).map(([key, label]) => `<option value="${key}">${label}</option>`).join("")}</select></div>
                ${input("careerResearchChecked", "Checked on", "date")}
                ${area("careerResearchNote", "What you found (required)")}
                <div class="col-12"><label class="form-label small" for="careerResearchSource">Source link (required except for Your angle)</label><input class="form-control form-control-sm" type="url" id="careerResearchSource" placeholder="https://"></div>
                <div class="col-12"><button class="btn btn-outline-secondary btn-sm" type="submit">Save research</button></div>
            </form>
        </details>
        <h4 class="h6 mt-3">Interview rounds and practice</h4>
        <div id="careerSessionList">${notes.sessions.length ? notes.sessions.map((session, index) => careerSessionHtml(session, index, remove)).join("") : '<p class="small muted">No transcripts or practice rounds yet.</p>'}</div>
        <details class="mt-2" open><summary class="small fw-semibold">Practise a round, or take a mock interview</summary>
            <p class="small muted mb-1">Mock interview: ALFRED asks one question at a time (out loud when the offline voice is installed), you answer by voice or typing, and your local AI says what worked and what to improve.</p>
            <div class="row g-2 mt-1">
                <div class="col-md-6"><label class="form-label small" for="careerPracticeRound">Round</label><select class="form-select form-select-sm" id="careerPracticeRound">
                    <option value="screen">Screen</option><option value="hiring-manager">Hiring manager</option><option value="technical">Technical</option>
                    <option value="system-design">Design or case study</option><option value="behavioral">Behavioural</option></select></div>
                <div class="col-md-6 d-flex align-items-end gap-2"><button class="btn btn-primary btn-sm" type="button" id="careerMockStart">Start mock interview</button>
                    <button class="btn btn-outline-secondary btn-sm" type="button" id="careerPracticeStart">Get all questions</button></div>
            </div>
            <form id="careerPracticeForm" class="mt-2"></form>
        </details>
        <details class="mt-2"><summary class="small">Import an interview transcript</summary>
            <form id="careerTranscriptForm" class="row g-2 mt-1">
                <div class="col-12"><label class="form-label small" for="careerTranscriptText">Transcript</label>
                    <textarea class="form-control form-control-sm" rows="6" id="careerTranscriptText" aria-describedby="careerTranscriptHelp"></textarea>
                    <p class="small muted mb-0" id="careerTranscriptHelp">Start with a block between two --- lines holding round, date, interviewer_role and source (debrief, manual, practice or mock), then one <code>**Interviewer:**</code> line per question and a <code>**Candidate:**</code> line for your answer. Kept only on this job.</p></div>
                ${careerSignalBoxes("careerTranscriptSignal")}
                <div class="col-12"><button class="btn btn-outline-secondary btn-sm" type="submit">Import transcript</button></div>
            </form>
        </details>
        <div id="careerNotesFeedback" class="d-none alert mt-2 mb-0" role="status" aria-live="polite"></div>`;
    const value = id => document.getElementById(id).value;
    const send = change => Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/interview-notes/`, {method: "POST", body: JSON.stringify({...change, revision: item.updated_at})})
        .then(data => {
            renderCareerOutcomeForm(data.opportunity);
            showCareerFeedback("careerNotesFeedback", "Saved.", "success");
        })
        .catch(error => showCareerFeedback("careerNotesFeedback", error.message, "danger"));
    document.getElementById("careerStoryForm").addEventListener("submit", event => {
        event.preventDefault();
        send({action: "add", kind: "story", item: {title: value("careerStoryTitle"), theme: value("careerStoryTheme"), situation: value("careerStorySituation"),
            task: value("careerStoryTask"), action: value("careerStoryAction"), result: value("careerStoryResult"), reflection: value("careerStoryReflection"), best_for: value("careerStoryBestFor")}});
    });
    const signals = prefix => [...host.querySelectorAll(`[data-signal-box="${prefix}"]:checked`)].map(box => box.value);
    document.getElementById("careerDebriefForm").addEventListener("submit", event => {
        event.preventDefault();
        send({action: "add", kind: "debrief", item: {on: value("careerDebriefOn"), interviewer: value("careerDebriefInterviewer"), round_type: value("careerDebriefRound"),
            outcome: value("careerDebriefOutcome"), questions: value("careerDebriefQuestions"), went_well: value("careerDebriefWell"), gaps: value("careerDebriefGaps"), next_steps: value("careerDebriefNext"),
            signals: signals("careerDebriefSignal")}});
    });
    document.getElementById("careerResearchForm").addEventListener("submit", event => {
        event.preventDefault();
        send({action: "add", kind: "research", item: {axis: value("careerResearchAxis"), note: value("careerResearchNote"), source_url: value("careerResearchSource"), checked_on: value("careerResearchChecked")}});
    });
    document.getElementById("careerTranscriptForm").addEventListener("submit", event => {
        event.preventDefault();
        send({action: "add", kind: "transcript", item: {text: value("careerTranscriptText"), signals: signals("careerTranscriptSignal")}});
    });
    const guideUrl = `/api/career/job-analyses/${item.id}/interview-notes/`;
    document.getElementById("careerResearchPromptLoad").addEventListener("click", () => Alfred.fetchJSON(guideUrl).then(data => {
        document.getElementById("careerResearchPrompt").innerHTML = `<label class="form-label small" for="careerResearchPromptText">Paste this into the search or assistant you choose. It names only the company and role.</label>
            <textarea class="form-control form-control-sm" rows="7" id="careerResearchPromptText" readonly>${Alfred.escapeHtml(data.research_prompt)}</textarea>`;
    }).catch(error => showCareerFeedback("careerNotesFeedback", error.message, "danger")));
    const practiceRequest = () => {
        stopCareerMockInterview();
        const ticket = ++careerPracticeTicket, form = document.getElementById("careerPracticeForm");
        const fresh = () => ticket === careerPracticeTicket && form.isConnected;
        const reply = Alfred.fetchJSON(`${guideUrl}?round=${encodeURIComponent(value("careerPracticeRound"))}`)
            .catch(error => { if (fresh()) showCareerFeedback("careerNotesFeedback", error.message, "danger"); throw error; });
        return then => reply.then(data => { if (fresh()) then(data.practice, form); }, () => {});
    };
    document.getElementById("careerMockStart").addEventListener("click", () =>
        practiceRequest()((practice, form) => runCareerMockInterview(item, practice, form, send)));
    document.getElementById("careerPracticeStart").addEventListener("click", () => {
        practiceRequest()((practice, form) => {
            form.innerHTML = `<p class="small muted">${Alfred.escapeHtml(practice.basis)}</p>
                ${practice.stated_priorities.length ? `<p class="small"><strong>What they said the role needs:</strong> ${practice.stated_priorities.map(row => `"${Alfred.escapeHtml(row.quote)}"`).join("; ")}</p>` : ""}
                ${practice.questions.map((row, index) => `<div class="mb-2" data-practice-turn="${index}"><label class="form-label small" for="careerPracticeAnswer${index}"><strong>${index + 1}. ${Alfred.escapeHtml(row.question)}</strong> <span class="muted">(${Alfred.escapeHtml(row.origin)})</span></label>
                    <textarea class="form-control form-control-sm" rows="3" id="careerPracticeAnswer${index}"></textarea>
                    <label class="form-label small mt-1" for="careerPracticeRating${index}">How did it feel?</label>
                    <select class="form-select form-select-sm w-auto" id="careerPracticeRating${index}"><option value="">Not rated</option><option value="strong">Strong</option><option value="solid">Solid</option><option value="gap">Gap</option></select>
                    <button class="btn btn-link btn-sm p-0 ms-2" type="button" data-practice-feedback="${index}">Comments from local AI</button>
                    <div class="small" id="careerPracticeFeedback${index}" aria-live="polite"></div></div>`).join("")}
                <button class="btn btn-outline-secondary btn-sm" type="submit">Save practice round and check answers</button>`;
            form.querySelectorAll("[data-practice-feedback]").forEach(button => button.addEventListener("click", () => {
                const index = Number(button.dataset.practiceFeedback), out = document.getElementById(`careerPracticeFeedback${index}`), e = Alfred.escapeHtml;
                button.disabled = true;
                out.textContent = "Asking your local model...";
                Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/practice-feedback/`, {method: "POST", body: JSON.stringify({
                    question: practice.questions[index].question, answer: value(`careerPracticeAnswer${index}`).trim(), round_type: practice.round_type})}).then(data => {
                    out.innerHTML = data.available ? `<p class="mb-1"><strong>Works:</strong> ${e(data.works)}</p><p class="mb-1"><strong>Improve:</strong> ${e(data.improve)}</p><p class="muted mb-0">${e(data.basis)}</p>`
                        : `<p class="mb-0">${e(data.issues.join(" "))}</p>`;
                }).catch(error => { out.innerHTML = `<p class="alert alert-danger mb-0" role="alert">${e(error.message)}</p>`; })
                    .finally(() => { button.disabled = false; });
            }));
            form.onsubmit = event => {
                event.preventDefault();
                const turns = practice.questions.map((row, index) => ({question: row.question, answer: value(`careerPracticeAnswer${index}`).trim(),
                    rating: value(`careerPracticeRating${index}`)})).filter(turn => turn.answer);
                if (!turns.length) { showCareerFeedback("careerNotesFeedback", "Answer at least one question first.", "danger"); return; }
                send({action: "add", kind: "practice", item: {round_type: practice.round_type, turns}});
            };
        });
    });
    host.querySelectorAll("[data-notes-remove]").forEach(button => button.addEventListener("click", () =>
        send({action: "remove", kind: button.dataset.notesRemove, index: Number(button.dataset.index)})));
}

// CAREER-07 mock interview: one question at a time, spoken and heard on this PC (voice.js), with local-AI comments after each answer.
function runCareerMockInterview(item, practice, form, send) {
    stopCareerMockInterview();
    if (!form?.isConnected) return;
    const e = Alfred.escapeHtml, turns = [], total = practice.questions.length;
    let index = 0, active = true, capture = null;  // capture: the AbortController of the current question's voice answer
    const stopVoice = () => { capture?.abort(); capture = null; AlfredVoice.stopSpeaking(); };
    stopCareerMockInterview = () => { active = false; stopVoice(); };
    stopVoice();
    form.onsubmit = event => event.preventDefault();
    const finish = () => {
        stopCareerMockInterview();
        form.innerHTML = turns.length
            ? `<p class="small mb-2" role="status">Mock interview finished: you answered ${turns.length} of ${total}. Save it to keep your answers and the checks against your CV.</p>
               <button class="btn btn-primary btn-sm" type="submit" id="careerMockSave">Save this practice round</button>`
            : `<p class="small mb-0" role="status">Mock interview finished with no answers, so there is nothing to save.</p>`;
        form.onsubmit = event => { event.preventDefault(); send({action: "add", kind: "practice", item: {round_type: practice.round_type, turns}}); };
    };
    const show = () => {
        stopVoice();
        if (index >= total) { finish(); return; }
        const row = practice.questions[index];
        form.innerHTML = `<p class="small muted mb-1">Question ${index + 1} of ${total} · ${e(row.origin)}</p>
            <p class="fw-semibold" id="careerMockQuestion">${e(row.question)}</p>
            <label class="form-label small" for="careerMockAnswer">Your answer</label>
            <textarea class="form-control form-control-sm" rows="4" id="careerMockAnswer"></textarea>
            <div class="d-flex flex-wrap gap-2 mt-2">
                <button type="button" class="btn btn-outline-primary btn-sm" id="careerMockSpeak" aria-pressed="false" hidden>Answer by voice</button>
                <button type="button" class="btn btn-primary btn-sm" id="careerMockNext">Done: give me feedback</button>
                <button type="button" class="btn btn-outline-secondary btn-sm" id="careerMockSkip">Skip</button>
                <button type="button" class="btn btn-outline-secondary btn-sm" id="careerMockEnd">End interview</button>
            </div>
            <div class="small mt-2" id="careerMockFeedback" aria-live="polite"></div>`;
        const answer = document.getElementById("careerMockAnswer"), out = document.getElementById("careerMockFeedback");
        const voice = document.getElementById("careerMockSpeak"), next = document.getElementById("careerMockNext");
        const current = () => active && form.isConnected && form.contains(answer);
        AlfredVoice.status().then(state => {
            if (!current() || answer.readOnly) return;
            if (state.speak) AlfredVoice.speak(row.question).catch(() => {});
            voice.hidden = !state.listen || !navigator.mediaDevices?.getUserMedia;
        });
        voice.addEventListener("click", async () => {
            if (!current() || answer.readOnly) return;
            if (capture) { AlfredVoice.stop(); return; }  // the owner's own Stop: what was said is still turned into text
            const mine = capture = new AbortController(), live = () => !mine.signal.aborted && current();
            voice.textContent = "Stop listening"; voice.setAttribute("aria-pressed", "true");
            try {
                const text = await AlfredVoice.listen(stage => {
                    if (live()) out.textContent = stage === "listening" ? "Listening. Answer as you would in the room; ALFRED stops when you pause." : "Turning your speech into text on this PC.";
                }, mine.signal);
                if (!live()) return;
                if (text) answer.value = [answer.value.trim(), text].filter(Boolean).join(" ");
                out.textContent = text ? "Check the text, then press Done." : "No speech was heard.";
            } catch (error) {
                if (!live()) return;
                out.textContent = error.name === "NotAllowedError" ? "Microphone access was not allowed." : error instanceof DOMException ? "The microphone could not start." : error.message;
            } finally {
                if (capture === mine) capture = null;
                if (current()) { voice.textContent = "Answer by voice"; voice.setAttribute("aria-pressed", "false"); }
            }
        });
        document.getElementById("careerMockSkip").addEventListener("click", () => { index++; show(); });
        document.getElementById("careerMockEnd").addEventListener("click", finish);
        next.onclick = () => {
            if (capture) { out.textContent = "Your spoken answer is still being turned into text. Press Done again when it appears."; return; }
            const text = answer.value.trim();
            if (!text) { out.textContent = "Answer first, or press Skip."; return; }
            turns.push({question: row.question, answer: text, rating: ""});
            stopVoice();
            next.disabled = true; answer.readOnly = true; voice.disabled = true;
            out.textContent = "Asking your local model...";
            Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/practice-feedback/`, {method: "POST", body: JSON.stringify({question: row.question, answer: text, round_type: practice.round_type})})
                .then(data => {
                    if (!current()) return;
                    out.innerHTML = data.available ? `<p class="mb-1"><strong>Works:</strong> ${e(data.works)}</p><p class="mb-1"><strong>Improve:</strong> ${e(data.improve)}</p><p class="muted mb-0">${e(data.basis)}</p>`
                        : `<p class="mb-0">${e(data.issues.join(" "))}</p>`;
                    if (data.available) AlfredVoice.status().then(state => current() && state.speak && AlfredVoice.speak(`What worked: ${data.works} To improve: ${data.improve}`).catch(() => {}));
                })
                .catch(error => { if (current()) out.innerHTML = `<p class="mb-0">${e(error.message)} Your answer is kept; carry on.</p>`; })
                .finally(() => {
                    if (!current()) return;
                    next.textContent = index + 1 < total ? "Next question" : "Finish";
                    next.disabled = false;
                    next.onclick = () => { index++; show(); };
                });
        };
    };
    show();
}

function renderCareerOutcomeForm(item) {
    stopCareerMockInterview();
    // Saving one part redraws the job: keep the panels the owner had open.
    const open = item && item.id === careerOpenApplication?.id ? [...document.querySelectorAll("#careerApplicationDetail details[id][open]")].map(box => box.id) : [];
    careerOpenApplication = item;
    if (item) renderCareerDetailHead(item);
    renderCareerApplication(item);
    renderCareerInterviewPrep(item);
    renderCareerApplicationKit(item);
    open.forEach(id => document.getElementById(id)?.setAttribute("open", ""));
    const target = document.getElementById("careerOutcomeFormPanel");
    if (!item) { target.replaceChildren(); return; }
    const saved = item.outcome || {}, evidence = item.salary_evidence || {};
    const value = key => Alfred.escapeHtml(String(saved[key] ?? evidence[key] ?? ""));
    target.innerHTML = `
        <form id="careerOutcomeForm" data-live-refresh-hold="true">
            <p class="small muted">Annual comparisons assume 12 months, 52 weeks, 260 days or 2,080 hours. They are estimates, not predicted pay.</p>
            <div class="row g-3">
                <div class="col-md-6"><label class="form-label" for="careerOutcomeDecision">Your decision</label>
                    <select class="form-select" id="careerOutcomeDecision" name="outcome" required>
                        <option value="">Choose a decision</option><option value="accepted">Accepted</option><option value="rejected">Rejected</option>
                    </select></div>
                <div class="col-md-6"><label class="form-label" for="careerOutcomeDate">Decision date</label>
                    <input class="form-control" id="careerOutcomeDate" name="decided_at" type="date" value="${value("decided_at")}" required></div>
                <div class="col-md-6"><label class="form-label" for="careerOutcomeSalaryMin">Salary evidence minimum</label>
                    <input class="form-control" id="careerOutcomeSalaryMin" name="salary_min" type="number" min="0.01" step="0.01" value="${value("salary_min")}" required></div>
                <div class="col-md-6"><label class="form-label" for="careerOutcomeSalaryMax">Salary evidence maximum</label>
                    <input class="form-control" id="careerOutcomeSalaryMax" name="salary_max" type="number" min="0.01" step="0.01" value="${value("salary_max")}" required></div>
                <div class="col-md-6"><label class="form-label" for="careerOutcomeCurrency">Recorded currency code</label>
                    <input class="form-control" id="careerOutcomeCurrency" name="salary_currency" maxlength="3" pattern="[A-Za-z]{3}" value="${value("salary_currency")}" required></div>
                <div class="col-md-6"><label class="form-label" for="careerOutcomePeriod">Salary period</label>
                    <select class="form-select" id="careerOutcomePeriod" name="salary_period" required>
                        <option value="">Choose a period</option><option value="year">Per year</option><option value="month">Per month</option><option value="week">Per week</option><option value="day">Per day</option><option value="hour">Per hour</option>
                    </select></div>
                <div class="col-12"><label class="form-label" for="careerOutcomeSource">Reviewed source URL</label>
                    <input class="form-control" id="careerOutcomeSource" name="source_url" type="url" value="${Alfred.escapeHtml(saved.source_url || item.job_url || "")}" required></div>
                <div class="col-12"><label class="form-label" for="careerOutcomeLocation">Location</label>
                    <input class="form-control" id="careerOutcomeLocation" name="location" value="${Alfred.escapeHtml(saved.location || item.location || "")}" required></div>
                <div class="col-12"><label class="form-label" for="careerOutcomeNotes">Your notes</label>
                    <textarea class="form-control" id="careerOutcomeNotes" name="notes" maxlength="1200">${value("notes")}</textarea></div>
                <div class="col-12"><label class="form-label" for="careerOutcomeReason">Reason for rejection, if applicable</label>
                    <textarea class="form-control" id="careerOutcomeReason" name="rejection_reason" maxlength="600">${value("rejection_reason")}</textarea></div>
            </div>
            <button class="btn btn-primary mt-3" type="submit">Save your outcome</button>
            <div id="careerOutcomeFeedback" class="d-none alert mt-3 mb-0" role="status" aria-live="polite"></div>
        </form>`;
    const form = document.getElementById("careerOutcomeForm");
    form.elements.outcome.value = saved.outcome || "";
    form.elements.salary_period.value = saved.salary_period || evidence.salary_period || "";  // not guessed when the posting does not say
    form.addEventListener("submit", event => {
        event.preventDefault();
        const button = form.querySelector("button[type=submit]"); button.disabled = true;
        const payload = Object.fromEntries(new FormData(form).entries()); payload.revision = item.updated_at;
        Alfred.fetchJSON(`/api/career/job-analyses/${item.id}/outcome/`, {method:"PATCH", body:JSON.stringify(payload)})
            .then(data => {
                renderCareerOutcomeForm(data.opportunity);
                showCareerFeedback("careerOutcomeFeedback", "Your outcome was saved as an owner report.", "success");
            })
            .catch(error => showCareerFeedback("careerOutcomeFeedback", error.message, "danger"))
            .finally(() => { button.disabled = false; });
    });
}

function formatCompensationAmount(value, currency) {
    const amount = Number(value || 0);
    if (/^[A-Z]{3}$/.test(currency || "")) {
        try {
            return new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 2 }).format(amount);
        } catch (_) { /* Unsupported code: show the amount without implying a currency. */ }
    }
    return `${amount.toLocaleString("en-IN", { maximumFractionDigits: 2 })} (currency not stated)`;
}

function renderCompensationBenchmark(benchmark) {
    const target = document.getElementById("careerCompensationPanel");
    if (!benchmark || !benchmark.available) {
        Alfred.setHTML(target, `<div class="mini-card"><div class="fw-semibold">Compensation Benchmark</div><div class="muted small mt-2">${Alfred.escapeHtml(benchmark?.summary || "Salary evidence will appear when Alfred finds pay-bearing job signals.")}</div></div>`);
        return;
    }
    const observations = (benchmark.salary_observations || []).map(item => {
        const link = openingSourceLink(item.url);
        const band = `${formatCompensationAmount(item.salary_min_annual, item.currency)} to ${formatCompensationAmount(item.salary_max_annual || item.salary_min_annual, item.currency)} annual`;
        return `<li class="insight-item surface-card">${Alfred.escapeHtml(item.source || "Source")} | ${Alfred.escapeHtml(item.location || "Location not specified")} | ${Alfred.escapeHtml(band)} | ${item.observed_at ? `Checked ${Alfred.escapeHtml(Alfred.formatDate(item.observed_at))}` : "Check date unavailable"}${link ? ` · <a href="${Alfred.escapeHtml(link)}" target="_blank" rel="noopener">Source</a>` : ""}</li>`;
    }).join("");
    Alfred.setHTML(target, `
        <div class="mini-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">Compensation Benchmark</div>
                    <div class="muted small mt-1">${Alfred.escapeHtml(benchmark.location_scope || "Global / Remote")} | ${benchmark.sample_count || 0} evidence point(s)</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(benchmark.summary || "")}</div>
                </div>
                <div class="text-end">
                    <div class="metric-value" style="font-size:1.4rem;">${Alfred.escapeHtml(formatCompensationAmount(benchmark.market_mid_annual || benchmark.market_min_annual, benchmark.currency))}</div>
                    <div class="muted small">Mid benchmark / year</div>
                </div>
            </div>
            <div class="muted small mt-3"><strong>Band:</strong> ${Alfred.escapeHtml(formatCompensationAmount(benchmark.market_min_annual, benchmark.currency))} to ${Alfred.escapeHtml(formatCompensationAmount(benchmark.market_max_annual || benchmark.market_min_annual, benchmark.currency))} annual</div>
            ${observations ? `<ul class="insight-list mb-0 mt-3">${observations}</ul>` : ""}
        </div>
    `);
}

function renderStudyPlan(plan) {
    const target = document.getElementById("careerStudyPlan");
    if (!plan || !(plan.tracks || []).length) {
        Alfred.setHTML(target, `<div class="empty-state">Study recommendations will appear once Alfred has enough profile, resume, or job-gap data.</div>`);
        return;
    }

    Alfred.setHTML(target, `
        <div class="mini-card">
            <div class="fw-semibold">${Alfred.escapeHtml(plan.experience_stage || "Current stage")}</div>
            <div class="muted small mt-1">${Alfred.escapeHtml(plan.stage_note || "")}</div>
            <div class="muted small mt-2">${Alfred.escapeHtml(plan.focus_window || "")}</div>
        </div>
        <div class="mini-card">
            <div class="fw-semibold mb-2">Why this list exists</div>
            <ul class="insight-list mb-0">
                ${(plan.signals || []).map(item => `<li class="insight-item">${Alfred.escapeHtml(item)}</li>`).join("")}
            </ul>
        </div>
        ${(plan.tracks || []).map(item => `
            <div class="mini-card">
                <div class="d-flex justify-content-between align-items-start gap-3">
                    <div>
                        <div class="fw-semibold">${Alfred.escapeHtml(item.skill || "Skill")}</div>
                        <div class="muted small mt-1">${Alfred.escapeHtml(item.reason || "")}</div>
                        <div class="muted small mt-2">${Alfred.escapeHtml((item.grounded_in || []).join(" | "))}</div>
                    </div>
                    <span class="status-pill ${careerPriorityTone(item.priority)}">${Alfred.escapeHtml(item.priority || "medium")}</span>
                </div>
            </div>
        `).join("")}
    `);
}

function renderLayoffNews(items) {
    const target = document.getElementById("careerLayoffNews");
    Alfred.setHTML(target, items.length ? items.map(item => `
        <div class="mini-card">
            <div class="fw-semibold">${Alfred.escapeHtml(item.title || "News item")}</div>
            <div class="muted small">${Alfred.escapeHtml(item.source || "Unknown source")} | ${Alfred.escapeHtml(item.published || "No publish time")}</div>
            <div class="mt-2"><a href="${Alfred.safeHref(item.link)}" target="_blank" rel="noopener">Open article</a></div>
        </div>
    `).join("") : `<div class="empty-state">No layoff news items were pulled from the configured feed right now.</div>`);
}

function openingSourceLink(value) {
    try {
        const url = new URL(value);
        if (url.protocol === "https:" && !url.username && !url.password) return url.href;
    } catch (_) { /* Untrusted feed links remain inactive. */ }
    return "";
}

function renderOpenings(items, counts = {}) {
    const target = document.getElementById("careerOpenings");
    const meta = document.getElementById("careerOpeningsMeta");
    if (meta) {
        const filteredCount = Number(counts.filtered_candidates ?? items.length);
        const totalCount = Number(counts.total_candidates ?? filteredCount);
        meta.textContent = filteredCount === totalCount
            ? `${filteredCount} job lead${filteredCount === 1 ? "" : "s"} matched your search. Availability is unverified.`
            : `${filteredCount} of ${totalCount} job leads match the active location filter. Availability is unverified.`;
    }
    Alfred.setHTML(target, items.length ? items.map(item => {
        const link = openingSourceLink(item.url), proof = openingSourceLink(item.source_evidence?.source_url);
        const labels = {fresh:"Fresh feed evidence; opening availability is unverified.", stale:"Stale cached lead; recheck the source.", unknown:"Unverified lead; freshness evidence is missing.", unavailable:"Source unavailable; cached lead only."};
        return `
        <div class="mini-card surface-card">
            <div class="fw-semibold">${Alfred.escapeHtml(item.title || "Opening")}</div>
            <div class="muted small">${Alfred.escapeHtml(item.company || "Unknown company")} | ${Alfred.escapeHtml(item.location || "Location not specified")}</div>
            <div class="muted small">${Alfred.escapeHtml(item.category || "")}${item.salary ? ` | ${Alfred.escapeHtml(item.salary)}` : ""}</div>
            <div class="muted small mt-2">${item.tags?.length ? Alfred.escapeHtml(item.tags.join(", ")) : ""}</div>
            <div class="muted small mt-2">${Alfred.escapeHtml(item.portal_name || "Source")} | rule-based relevance ${Alfred.formatNumber(item.relevance_score || 0, 0)}/100; not a hiring probability</div>
            <div class="muted small mt-2" data-opening-source-status="${Alfred.escapeHtml(item.source_status || "unknown")}">${Alfred.escapeHtml(labels[item.source_status] || labels.unknown)} ${item.source_evidence?.verified_at ? `Checked ${Alfred.escapeHtml(item.source_evidence.verified_at)}.` : ""} ${item.source_evidence?.stale_after ? `Evidence expires ${Alfred.escapeHtml(item.source_evidence.stale_after)}.` : ""}</div>
            <div class="muted small mt-2">${item.publication_date ? `Posted ${Alfred.escapeHtml(item.publication_date)}.` : "Posting date not stated."}</div>
            <div class="muted small mt-2">${(item.match_reasons || []).length ? Alfred.escapeHtml(item.match_reasons.join(" ")) : "No direct title or skill overlap with your role and tracked skills."}</div>
            <div class="mt-2">${link ? `<a href="${Alfred.escapeHtml(link)}" target="_blank" rel="noopener">View posting</a>` : "Posting link unavailable"}${proof ? ` · <a href="${Alfred.escapeHtml(proof)}" target="_blank" rel="noopener">Source feed</a>` : ""}</div>
        </div>
    `; }).join("") : `<div class="empty-state">No source-backed job leads are available for this search.</div>`);
}

function hydrateCareerForm(profile) {
    const form = document.getElementById("careerProfileForm");
    form.role.value = profile.role || "";
    form.experience_years.value = profile.experience_years ?? 0;
    form.skills.value = profile.skills || "";
    form.last_salary.value = profile.last_salary ?? 0;
    form.salary_currency.value = profile.salary_currency || "";
}

function submitCareerProfile(event) {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.currentTarget).entries());
    payload.experience_years = Number(payload.experience_years || 0);
    payload.last_salary = Number(payload.last_salary || 0);

    Alfred.fetchJSON("/api/career/", {
        method: "PUT",
        body: JSON.stringify(payload),
    })
        .then(() => {
            showCareerFeedback("careerFormFeedback", "Career profile updated.", "success");
            loadCareerDashboard();
        })
        .catch(error => showCareerFeedback("careerFormFeedback", error.message, "danger"));
}

function submitCareerResume(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fileInput = form.elements.resume;
    const files = Array.from(fileInput?.files || []);
    if (!files.length) {
        showCareerFeedback("careerResumeFeedback", "Choose at least one resume or CV file first.", "warning");
        return;
    }

    const submitButton = form.querySelector("button[type='submit']");
    if (submitButton) {
        submitButton.disabled = true;
    }

    Alfred.showUploadProgress("careerResumeFeedback", {
        phase: "preparing",
        percent: 0,
        current: 1,
        total: files.length,
    });

    Alfred.uploadFilesSequentially(
        files,
        (file, uploadContext) => Alfred.uploadJSON("/api/career/resumes/upload/", {
            method: "POST",
            body: Alfred.buildSingleFileFormData(form, "resume", file),
            onUploadState: uploadContext?.reportProgress,
        }),
        {
            onProgress: state => Alfred.showUploadProgress("careerResumeFeedback", state),
        },
    )
        .then(results => {
            const summary = summarizeCareerResumeBatch(results);
            if (summary.succeeded.length) {
                form.reset();
                loadCareerResumeChoices();
                loadCareerDashboard();
            }
            showCareerFeedback("careerResumeFeedback", summary.message, summary.tone);
        })
        .finally(() => {
            if (submitButton) {
                submitButton.disabled = false;
            }
        });
}

function submitCareerJobMatch(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const select = document.getElementById("careerRecruiterResume");
    if (form.dataset.submitting === "true" || select.disabled) return;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.resume_id = select.value;
    const button = form.querySelector("button[type='submit']");
    button.disabled = true;
    form.dataset.submitting = "true";
    showCareerFeedback("careerJobFeedback", "Analyzing the job link against the selected resume…", "info");
    Alfred.fetchJSON("/api/career/job-match/", {
        method: "POST",
        body: JSON.stringify(payload),
    })
        .then(() => {
            showCareerFeedback("careerJobFeedback", "Job link analyzed. It is in Applications, ready for you to approve.", "success");
            loadCareerDashboard();
            loadCareerTracker();
        })
        .catch(error => {
            showCareerFeedback("careerJobFeedback", error.message, error.code === "already_saved" ? "warning" : "danger");
            if (error.code !== "already_saved") return;
            const open = Object.assign(document.createElement("button"), {type: "button", className: "btn btn-outline-secondary btn-sm d-block mt-2", textContent: "Open it"});
            open.addEventListener("click", () => openCareerApplication(error.payload.existing_id));
            document.getElementById("careerJobFeedback").append(open);
        })
        .finally(() => {
            delete form.dataset.submitting;
            button.disabled = select.disabled;
        });
}

function loadCareerResumeChoices() {
    const form = document.getElementById("careerRecruiterForm");
    const select = form.elements.resume_id;
    const reload = document.getElementById("careerRecruiterResumeReload");
    const status = document.getElementById("careerRecruiterResumeStatus");
    const jobForm = document.getElementById("careerJobMatchForm");
    const previous = select.value;
    select.disabled = reload.disabled = true;
    form.querySelector("button[type='submit']").disabled = true;
    jobForm.querySelector("button[type='submit']").disabled = true;
    status.textContent = "Loading your saved resumes…";
    return Alfred.fetchJSON("/api/career/resumes/").then(data => {
        const resumes = Array.isArray(data) ? data : data.results;
        select.replaceChildren(new Option("Latest saved resume (manual profile if none)", ""));
        resumes.forEach(resume => select.add(new Option(`${resume.file_name} — ${resume.parser_status_label}`, resume.id)));
        if (previous && !resumes.some(resume => String(resume.id) === previous)) {
            select.add(new Option("Previously selected resume unavailable; choose another", previous));
        }
        select.value = previous;
        select.disabled = false;
        renderCareerResumeCompareChoices(resumes);
        status.textContent = "Used for recruiter and job-link matching. Only your saved resumes are listed. Matching captures these fields; later edits do not rewrite earlier analyses.";
    }).catch(() => {
        select.replaceChildren(new Option("Resume list unavailable", previous));
        status.textContent = "Resume list unavailable. Reload to retry; your recruiter text and attachment are preserved.";
        document.getElementById("careerResumeCompareResult").textContent = "Your CV list could not load, so versions cannot be compared. Reload to retry.";
    }).finally(() => {
        reload.disabled = false;
        form.querySelector("button[type='submit']").disabled = select.disabled || form.dataset.submitting === "true";
        jobForm.querySelector("button[type='submit']").disabled = select.disabled || jobForm.dataset.submitting === "true";
    });
}

function submitCareerRecruiterLead(event) {
    event.preventDefault();
    const form = event.currentTarget;
    if (form.dataset.submitting === "true" || form.elements.resume_id.disabled) return;
    const textValue = form.elements.message_text?.value?.trim() || "";
    const attachment = form.elements.attachment?.files?.[0];
    if (!textValue && !attachment) {
        showCareerFeedback("careerRecruiterFeedback", "Paste recruiter mail text or choose a JD attachment first.", "warning");
        return;
    }
    const selected = form.elements.resume_id.value;
    const body = new FormData(form);
    const button = form.querySelector("button[type='submit']");
    button.disabled = true;
    form.dataset.submitting = "true";
    showCareerFeedback("careerRecruiterFeedback", "Analyzing the selected resume and recruiter evidence…", "info");
    Alfred.fetchJSON("/api/career/recruiter-match/", {
        method: "POST",
        body,
    })
        .then(() => {
            form.reset();
            form.elements.resume_id.value = selected;
            showCareerFeedback("careerRecruiterFeedback", "Recruiter lead analyzed. It is in Applications, ready for you to approve.", "success");
            loadCareerDashboard();
            loadCareerTracker();
        })
        .catch(error => showCareerFeedback("careerRecruiterFeedback", error.message, "danger"))
        .finally(() => {
            delete form.dataset.submitting;
            button.disabled = form.elements.resume_id.disabled;
        });
}

function hydrateSimulationForm(profile, projection) {
    const form = document.getElementById("careerSimulationForm");
    form.monthly_income.value = projection.current_income || "";
    form.variable_income.value = "";
    form.rent_or_emi.value = "";
    form.city.value = "";
    form.experience_years.value = profile.experience_years ?? "";
    form.skills.value = profile.skills || "";
}

function submitCareerSimulation(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = {};
    const monthlyIncome = form.monthly_income.value.trim();
    const variableIncome = form.variable_income.value.trim();
    const rentOrEmi = form.rent_or_emi.value.trim();
    const city = form.city.value.trim();
    const experienceYears = form.experience_years.value.trim();
    const skills = form.skills.value
        .split(",")
        .map(item => item.trim())
        .filter(Boolean);

    if (monthlyIncome) {
        payload.monthly_income = Number(monthlyIncome);
    }
    if (variableIncome) {
        payload.variable_income = Number(variableIncome);
    }
    if (rentOrEmi) {
        payload.rent_or_emi = Number(rentOrEmi);
    }
    if (city) {
        payload.city = city;
    }
    if (experienceYears) {
        payload.experience_years = Number(experienceYears);
    }
    if (skills.length) {
        payload.skills = skills;
    }

    if (!Object.keys(payload).length) {
        showCareerFeedback("careerSimulationFeedback", "Provide at least one scenario input to simulate.", "warning");
        return;
    }

    Alfred.fetchJSON("/api/career/projection/simulate/", {
        method: "POST",
        body: JSON.stringify(payload),
    })
        .then(data => {
            renderSimulationPanel(data);
            showCareerFeedback("careerSimulationFeedback", "Simulation updated.", "success");
        })
        .catch(error => showCareerFeedback("careerSimulationFeedback", error.message, "danger"));
}

function renderSimulationPanel(simulation) {
    const target = document.getElementById("careerSimulationPanel");
    const baseline = simulation?.baseline || careerSimulationBaseline;
    const scenario = simulation?.scenario || null;
    if (!baseline) {
        Alfred.setHTML(target, `<div class="empty-state">Projection data is not available yet.</div>`);
        return;
    }

    const baselineYear1 = baseline.projections?.[0]?.projected_income || 0;
    const baselineYear5 = baseline.projections?.at(-1)?.projected_income || 0;
    const scenarioYear1 = scenario?.projections?.[0]?.projected_income || 0;
    const scenarioYear5 = scenario?.projections?.at(-1)?.projected_income || 0;
    const assumptions = simulation?.assumptions || null;
    const baselineReasoning = Array.isArray(baseline.reasoning) ? baseline.reasoning.slice(0, 3) : [];
    const scenarioReasoning = Array.isArray(scenario?.reasoning) ? scenario.reasoning.slice(0, 3) : [];

    Alfred.setHTML(target, `
        <div class="soft-grid two-up">
            <div class="mini-card">
                <div class="fw-semibold">Baseline</div>
                <div class="muted small mt-1">${Alfred.escapeHtml(baseline.projection_mode || "Estimate")}</div>
                <div class="mt-3">Year 1 <strong>${baselineYear1 > 0 ? Alfred.formatCurrency(baselineYear1) : "Unavailable"}</strong></div>
                <div class="mt-2">Year 5 <strong>${baselineYear5 > 0 ? Alfred.formatCurrency(baselineYear5) : "Unavailable"}</strong></div>
                <div class="muted small mt-3">${Alfred.escapeHtml(baseline.projection_method || "")}</div>
                ${baselineReasoning.length ? `<div class="muted small mt-3">${baselineReasoning.map(item => Alfred.escapeHtml(item.label || "")).join(" | ")}</div>` : ""}
            </div>
            <div class="mini-card">
                <div class="fw-semibold">Scenario</div>
                <div class="muted small mt-1">${scenario ? Alfred.escapeHtml(scenario.projection_mode || "Estimate") : "Run a scenario"}</div>
                <div class="mt-3">Year 1 <strong>${scenario ? (scenarioYear1 > 0 ? Alfred.formatCurrency(scenarioYear1) : "Unavailable") : "Not simulated"}</strong></div>
                <div class="mt-2">Year 5 <strong>${scenario ? (scenarioYear5 > 0 ? Alfred.formatCurrency(scenarioYear5) : "Unavailable") : "Not simulated"}</strong></div>
                <div class="muted small mt-3">${scenario ? Alfred.escapeHtml(scenario.projection_method || "") : "Scenario details appear here after a run."}</div>
                ${scenarioReasoning.length ? `<div class="muted small mt-3">${scenarioReasoning.map(item => Alfred.escapeHtml(item.label || "")).join(" | ")}</div>` : ""}
            </div>
        </div>
        <div class="mini-card">
            <div class="fw-semibold mb-2">Change Summary</div>
            <div class="data-stack">
                <div class="data-row">
                    <div class="data-label">Year 1 delta</div>
                    <div class="data-value">${scenario ? (simulation.delta?.year_1_projected_income == null ? "Unavailable" : Alfred.formatCurrency(simulation.delta.year_1_projected_income)) : "Run a scenario"}</div>
                </div>
                <div class="data-row">
                    <div class="data-label">Year 5 delta</div>
                    <div class="data-value">${scenario ? (simulation.delta?.year_5_projected_income == null ? "Unavailable" : Alfred.formatCurrency(simulation.delta.year_5_projected_income)) : "Run a scenario"}</div>
                </div>
            </div>
        </div>
        ${assumptions ? `
            <div class="mini-card">
                <div class="fw-semibold mb-2">Assumptions</div>
                <div class="muted small">Macro context locked: ${assumptions.macro_context_locked ? "Yes" : "No"}</div>
                <div class="muted small mt-2">Source: ${Alfred.escapeHtml(assumptions.macro_source || "")}</div>
                <div class="muted small mt-2">Overridden fields: ${Alfred.escapeHtml((assumptions.overridden_fields || []).join(", ") || "None")}</div>
                <div class="muted small mt-2">${Alfred.escapeHtml(assumptions.explainability_note || "")}</div>
            </div>
        ` : ""}
    `);
}

function renderCareerResumeCompareChoices(resumes) {
    const form = document.getElementById("careerResumeCompareForm");
    const result = document.getElementById("careerResumeCompareResult");
    const ordered = [...resumes].sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)) || a.id - b.id);
    const ready = ordered.length >= 2;
    [form.elements.from, form.elements.to].forEach(select => {
        select.replaceChildren(...ordered.map(resume => new Option(`${resume.file_name} (uploaded ${String(resume.created_at).slice(0, 10)})`, resume.id)));
        select.disabled = !ready;
    });
    form.querySelector("button[type='submit']").disabled = !ready;
    if (ready) {
        form.elements.from.value = ordered[ordered.length - 2].id;
        form.elements.to.value = ordered[ordered.length - 1].id;
    }
    result.textContent = ready ? "" : "Upload a second CV to compare versions.";
    if (form.dataset.bound) return;
    form.dataset.bound = "true";
    form.addEventListener("submit", event => {
        event.preventDefault();
        const query = new URLSearchParams({from: form.elements.from.value, to: form.elements.to.value});
        result.textContent = "Comparing…";
        Alfred.fetchJSON(`/api/career/resumes/compare/?${query}`).then(data => {
            const list = items => Alfred.escapeHtml(items.length ? items.join(", ") : "None");
            const change = item => item.changed ? `${Alfred.escapeHtml(String(item.from ?? "Not stated"))} → ${Alfred.escapeHtml(String(item.to ?? "Not stated"))}` : `Unchanged (${Alfred.escapeHtml(String(item.to ?? "Not stated"))})`;
            result.innerHTML = `<table class="table table-sm mb-0"><caption>${Alfred.escapeHtml(data.from.file_name)} compared with ${Alfred.escapeHtml(data.to.file_name)}</caption>
                <tbody><tr><th scope="row">Skills added</th><td>${list(data.added_skills)}</td></tr>
                <tr><th scope="row">Skills removed</th><td>${list(data.removed_skills)}</td></tr>
                <tr><th scope="row">Skills in both</th><td>${list(data.kept_skills)}</td></tr>
                <tr><th scope="row">Role</th><td>${change(data.role)}</td></tr>
                <tr><th scope="row">Years of experience</th><td>${change(data.experience_years)}</td></tr></tbody></table>`;
        }).catch(error => { result.textContent = error.message; });
    });
}

function showCareerFeedback(elementId, message, tone) {
    const box = document.getElementById(elementId);
    box.className = `alert alert-${tone} mb-0`;
    box.textContent = message;
    box.classList.remove("d-none");
}

function dedupeEvidence(items) {
    const seen = new Set();
    const result = [];
    items.forEach(item => {
        if (!item || (!item.source_url && !item.source_name && !item.title)) {
            return;
        }
        const key = `${item.source_url || ""}|${item.verified_at || ""}|${item.title || ""}`;
        if (seen.has(key)) {
            return;
        }
        seen.add(key);
        result.push(item);
    });
    return result;
}

function careerTone(value) {
    const normalized = String(value || "").toLowerCase();
    if (normalized === "favorable" || normalized === "go") {
        return "status-stable";
    }
    if (normalized === "build" || normalized === "prepare") {
        return "status-guarded";
    }
    if (normalized === "guarded" || normalized === "hold") {
        return "status-high";
    }
    return "status-low";
}

function careerPriorityTone(value) {
    const normalized = String(value || "").toLowerCase();
    if (normalized === "high") {
        return "status-high";
    }
    if (normalized === "medium") {
        return "status-guarded";
    }
    return "status-low";
}

function summarizeCareerResumeBatch(results) {
    const summary = Alfred.summarizeUploadBatch(results, { itemLabel: "resume", successVerb: "uploaded" });
    const parsedCount = summary.succeeded.filter(result => result.data?.resume?.parser_status === "parsed").length;
    const reviewCount = summary.succeeded.length - parsedCount;
    const extras = [];

    if (parsedCount) {
        extras.push(`${parsedCount} parsed cleanly`);
    }
    if (reviewCount) {
        extras.push(`${reviewCount} marked for review`);
    }

    return {
        ...summary,
        tone: reviewCount && !summary.failed.length ? "warning" : summary.tone,
        message: extras.length ? `${summary.message} ${extras.join(" | ")}.` : summary.message,
    };
}
