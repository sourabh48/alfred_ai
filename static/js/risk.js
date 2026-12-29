let riskChart;

document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("riskRoot")) {
        return;
    }

    document.getElementById("riskForm").addEventListener("submit", submitRiskForm);
    loadRiskDashboard();
    Alfred.enableLiveRefresh("risk-live", loadRiskDashboard, { rootId: "riskRoot" });
});

function loadRiskDashboard() {
    return Alfred.fetchJSON("/api/risk/outlook/")
        .then(data => {
            const items = data.history || [];
            renderRiskHero(data.summary || {}, data.outlook || {}, items);
            renderRiskSummary(data.summary || {}, data.outlook || {}, data.consolidated_risks || [], items);
            renderRiskBoard(data.consolidated_risks || []);
            renderRiskChart(data.consolidated_risks || []);
            renderRiskInsights(data.insights || []);
            renderRiskMacroContext(data.macro_context || {});
            renderRiskGrounding(data.grounding || {});
            renderRiskEvidence(data.evidence || []);
            renderRiskSignals(data.module_signals || {});
            renderRiskActions(data.action_items || []);
            renderRiskTable(items);
            renderRiskNews(data.related_news || []);
            Alfred.clearPageAlert("riskRoot");
        })
        .catch(error => {
            Alfred.upsertPageAlert("riskRoot", error.message, "danger");
        });
}

const RISK_WORDS = {critical: "Very high", high: "High", guarded: "Medium", medium: "Medium", low: "Low"};

// A score that was not computed shows as a dash, never as a measured 0.
function scoreOrDash(value) {
    return value == null ? "—" : Alfred.formatNumber(value, 0);
}

function renderRiskHero(summary, outlook, items) {
    const latest = items[0];
    document.getElementById("riskHighestValue").textContent = scoreOrDash(summary.highest_score);
    document.getElementById("riskHighestLabel").textContent = summary.highest_label || "No data";
    document.getElementById("riskHeroCopy").textContent = latest
        ? `You last rated your risks on ${Alfred.formatDate(latest.timestamp)}.`
        : "Rate your risks to see how they change.";
}

function renderRiskSummary(summary, outlook, consolidated, items) {
    const cards = [
        {
            title: "All risks together",
            value: outlook.average == null ? "Not known" : `${Alfred.formatNumber(outlook.average, 0)} of 100`,
            copy: `${summary.rated_category_count ?? consolidated.length} of ${consolidated.length} risks have enough data to score`,
        },
        {
            title: "News that touches them",
            value: Alfred.formatNumber(summary.news_count || 0, 0),
            copy: "Under News and economy",
        },
        {
            title: "Things to do",
            value: Alfred.formatNumber(summary.action_count || 0, 0),
            copy: "Listed below, most urgent first",
        },
    ];

    Alfred.setHTML(document.getElementById("riskSummaryCards"), cards.map(card => `
        <article class="surface-card">
            <p class="metric-kicker">${card.title}</p>
            <p class="metric-value">${card.value}</p>
            <p class="metric-caption">${card.copy}</p>
        </article>
    `).join(""));
}

function renderRiskBoard(items) {
    const target = document.getElementById("riskBoard");
    Alfred.setHTML(target, items.length ? items.map(item => `
        <div class="mini-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.label)} ${["insufficient_history", "not_tracked"].includes(item.trend) ? "" : `<span class="muted small">${{rising: "going up", falling: "going down"}[item.trend] || "steady"}</span>`}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(item.note || "")}</div>
                    <div class="small mt-2">${(item.drivers || []).map(driver => Alfred.escapeHtml(driver)).join(" · ")}</div>
                    ${(item.coverage?.missing_inputs || []).length ? `<div class="muted small mt-2">To score this better, add ${Alfred.escapeHtml(item.coverage.missing_inputs.join(", "))}.</div>` : ""}
                </div>
                <span class="flex-shrink-0 ${item.level === "insufficient_data" ? "chip-neutral" : `status-pill ${riskTone(item.level)}`}">${item.level === "insufficient_data" ? "not enough data yet" : `${RISK_WORDS[item.level] || Alfred.escapeHtml(item.level)} · ${Alfred.formatNumber(item.score || 0, 0)}`}</span>
            </div>
        </div>
    `).join("") : `<div class="empty-state">Nothing to show yet.</div>`);
}

function renderRiskChart(items) {
    const canvas = document.getElementById("riskRadar");
    const meta = document.getElementById("riskRadarMeta");
    if (!items.length) {
        meta.textContent = "Nothing to draw yet.";
        riskChart = Alfred.renderChart(riskChart, canvas, {
            type: "radar",
            data: { labels: [], datasets: [{ label: "Current risk", data: [] }] },
            options: {
                plugins: { legend: { display: false } },
                scales: { r: { min: 0, max: 100 } },
            },
        });
        return;
    }

    const insufficient = items.filter(item => item.coverage?.status === "insufficient_data").length;
    meta.textContent = insufficient
        ? `Further out is a higher risk. ${insufficient} without enough data ${insufficient === 1 ? "is" : "are"} left out.`
        : "Further out is a higher risk.";
    const labels = items.map(item => item.label);
    const values = items.map(item => item.coverage?.status === "insufficient_data" ? null : (item.score || 0));

    riskChart = Alfred.renderChart(riskChart, canvas, {
        type: "radar",
        data: {
            labels,
            datasets: [{
                label: "Current risk",
                data: values,
                borderWidth: 2,
            }],
        },
        options: {
            scales: {
                r: {
                    min: 0,
                    max: 100,
                },
            },
        },
    });
}

function renderRiskInsights(items) {
    const target = document.getElementById("riskInsightList");
    Alfred.setHTML(target, items.length
        ? items.map(item => `<li class="insight-item">${Alfred.escapeHtml(item)}</li>`).join("")
        : `<li class="insight-item">Nothing stands out right now.</li>`);
}

function renderRiskMacroContext(context) {
    const percent = value => value == null ? "Not known" : `${Alfred.formatNumber(value, 1)}%`;
    Alfred.setHTML(document.getElementById("riskMacroContext"), [
        ["Unemployment", percent(context.unemployment?.latest_value), context.unemployment?.latest_year || ""],
        ["Rise in prices (inflation)", percent(context.inflation?.latest_value), context.inflation?.latest_year || ""],
        ["Share market, last month", percent(context.market?.one_month_return_pct), "NIFTY"],
        ["How much the share market swings", (context.market?.india_vix ?? context.market?.realized_volatility_pct) == null ? "Not known" : Alfred.formatNumber(context.market.india_vix ?? context.market.realized_volatility_pct, 1), "India VIX; above 20 is rough"],
    ].map(([label, value, note]) => `
        <div class="data-row">
            <div class="data-label">${label}</div>
            <div class="data-value">${Alfred.escapeHtml(String(value))} <span class="muted small">${Alfred.escapeHtml(String(note))}</span></div>
        </div>
    `).join(""));
}

function renderRiskEvidence(items) {
    const target = document.getElementById("riskEvidenceList");
    Alfred.setHTML(target, items.length ? items.map(item => `
        <div class="mini-card">
            <div class="fw-semibold">${Alfred.escapeHtml(item.title || item.source_name)}</div>
            <div class="muted small">${Alfred.escapeHtml(item.source_name || "Source")}${item.verified_at ? ` · checked ${Alfred.formatDateTime(item.verified_at)}` : ""}${item.status === "stale" ? " · an older copy" : ""}</div>
            <div class="muted small mt-2">${Alfred.escapeHtml(item.summary || "")}</div>
            ${item.source_url ? `<div class="mt-2"><a href="${Alfred.safeHref(item.source_url)}" target="_blank" rel="noopener">Open source</a></div>` : ""}
        </div>
    `).join("") : `<div class="empty-state">No outside sources yet.</div>`);
}

function renderRiskGrounding(grounding) {
    const listTarget = document.getElementById("riskGroundingList");
    const history = grounding.history || {};
    const notes = grounding.notes || [];

    const entries = [
        history.liquid_cash == null ? "Savings: unknown until a bank account is added" : `Savings: ${Alfred.formatCurrency(history.liquid_cash)}`,
        Number(history.monthly_income) > 0 ? `Income a month: ${Alfred.formatCurrency(history.monthly_income)}` : "Income: not known",
        `EMIs a month: ${Alfred.formatCurrency(history.monthly_emi || 0)}`,
        `People who depend on you: ${Alfred.formatNumber(history.dependents || 0, 0)}`,
        ...notes,
    ];
    Alfred.setHTML(listTarget, entries.map(item => `<li class="insight-item">${Alfred.escapeHtml(item)}</li>`).join(""));
}

function renderRiskSignals(signals) {
    const outOf = (value, top) => value == null ? "Not known" : `${Alfred.formatNumber(value, 0)} of ${top}`;
    Alfred.setHTML(document.getElementById("riskSignalBoard"), [
        ["Risk in the job market", outOf(signals.career_market_risk, 100)],
        ["Match with the last job you checked", outOf(signals.job_fit_score, 100)],
        ["EMIs, share of income", signals.loan_dti == null ? "Not known" : Alfred.formatPercent(signals.loan_dti)],
        ["Fixed costs (rent and EMIs), share of income", signals.debt_burden_pct == null ? "Not known" : Alfred.formatPercent(signals.debt_burden_pct)],
        ["Savings, less card debt, cover", signals.emergency_months == null ? "Not known" : `${Alfred.formatNumber(signals.emergency_months, 1)} months`],
        ["Stress you noted", signals.average_stress == null ? "Not known" : `${Alfred.formatNumber(signals.average_stress, 1)} of 10`],
        ["Your sleep", signals.average_sleep == null ? "Not known" : `${Alfred.formatNumber(signals.average_sleep, 1)} hours`],
        ["Vehicle papers in order", signals.mobility_document_compliance == null ? "Not known" : `${Alfred.formatNumber(signals.mobility_document_compliance, 0)}%`],
        ["Vehicle condition", outOf(signals.mobility_condition_score, 100)],
    ].map(([label, value]) => `
        <div class="data-row">
            <div class="data-label">${label}</div>
            <div class="data-value text-nowrap">${Alfred.escapeHtml(String(value))}</div>
        </div>
    `).join(""));
}

function renderRiskActions(items) {
    const target = document.getElementById("riskActionList");
    Alfred.setHTML(target, items.length ? items.map(item => `
        <div class="mini-card">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.title)}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(item.note || "")}</div>
                </div>
                <span class="status-pill ${riskTone(item.priority)}">${RISK_WORDS[item.priority] || "Low"}</span>
            </div>
        </div>
    `).join("") : `<div class="empty-state">Nothing to do right now.</div>`);
}

function renderRiskTable(items) {
    const body = document.getElementById("riskTableBody");
    if (!items.length) {
        Alfred.setHTML(body, `<tr><td colspan="4" class="text-center muted py-4">No ratings yet. Give your first one above.</td></tr>`);
        return;
    }

    Alfred.setHTML(body, items.map(item => `
        <tr>
            <td>${Alfred.formatDateTime(item.timestamp)}</td>
            <td class="text-end">${Alfred.formatNumber(item.layoff_risk, 0)}</td>
            <td class="text-end">${Alfred.formatNumber(item.illness_risk, 0)}</td>
            <td class="text-end">${Alfred.formatNumber(item.relocation_risk, 0)}</td>
        </tr>
    `).join(""));
}

function renderRiskNews(items) {
    const target = document.getElementById("riskNewsList");
    Alfred.setHTML(target, items.length ? items.map(item => `
        <div class="mini-card">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.title || "News item")}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.bucket || "Risk")} · ${Alfred.escapeHtml(item.source || "Source not given")}${item.published ? ` · ${Alfred.escapeHtml(item.published)}` : ""}</div>
                </div>
                <a href="${Alfred.safeHref(item.link)}" target="_blank" rel="noopener" aria-label="Open ${Alfred.escapeHtml(item.title || "News item")} (new tab)">Open</a>
            </div>
        </div>
    `).join("") : `<div class="empty-state">No related news right now.</div>`);
}

function submitRiskForm(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    ["layoff_risk", "illness_risk", "relocation_risk"].forEach(key => {
        payload[key] = Number(payload[key] || 0);
    });

    Alfred.fetchJSON("/api/risk/", {
        method: "POST",
        body: JSON.stringify(payload),
    })
        .then(() => {
            form.reset();
            showRiskFeedback("Saved.", "success");
            loadRiskDashboard();
        })
        .catch(error => showRiskFeedback(error.message, "danger"));
}

function showRiskFeedback(message, tone) {
    const box = document.getElementById("riskFormFeedback");
    box.className = `alert alert-${tone} mb-0`;
    box.textContent = message;
    box.classList.remove("d-none");
}

function riskTone(value) {
    if (value === "critical" || value === "high") {
        return "status-high";
    }
    if (value === "guarded" || value === "medium") {
        return "status-guarded";
    }
    return "status-low";
}
