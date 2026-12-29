let recommendationQuery = "";
const PERSONAS = {
    online_shopper: "You shop online a lot", foodie: "You spend a lot on food", frequent_traveler: "You travel often",
    bill_payer: "Bills lead your spending", high_income: "Higher income", mid_income: "Middle income",
    budget_conscious: "Careful with money", has_dependents: "Family depends on you", has_family: "Family depends on you",
    retirement_planning: "Close to retirement", high_saver: "You save a lot", investment_beginner: "New to investing",
};

document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("recommendationsRoot")) {
        return;
    }

    document.getElementById("recommendationFilters").addEventListener("submit", submitRecommendationFilters);
    loadRecommendations();
    Alfred.enableLiveRefresh("recommendations-live", loadRecommendations, { rootId: "recommendationsRoot" });
});

function loadRecommendations(queryOrOptions = recommendationQuery) {
    if (typeof queryOrOptions === "object" && queryOrOptions !== null) {
        queryOrOptions = recommendationQuery;
    }
    recommendationQuery = queryOrOptions || "";
    return Alfred.fetchJSON(`/api/integrations/recommendations/overview/${recommendationQuery ? `?${recommendationQuery}` : ""}`)
        .then(data => {
            renderRecommendationHero(data.profile || {});
            renderRecommendationSummary(data);
            renderInvestmentRecommendations(data.investments || {});
            renderInsuranceRecommendations(data.insurance || {});
            renderGrounding(data.grounding || {});
            Alfred.clearPageAlert("recommendationsRoot");
        })
        .catch(error => {
            Alfred.upsertPageAlert("recommendationsRoot", error.message, "danger");
        });
}

function renderRecommendationHero(profile) {
    document.getElementById("recommendationPersonaValue").textContent = PERSONAS[(profile.persona || [])[0]] || "Not enough data yet";
    document.getElementById("recommendationRiskValue").textContent = {conservative: "low", moderate: "medium", aggressive: "high"}[profile.risk_appetite] || "not known";
    document.getElementById("recommendationHeroCopy").textContent = Number(profile.monthly_expenses) > 0 ? `You spend most on ${profile.top_category || "other things"}.` : "Add your spending to see where most of it goes.";
}

function renderRecommendationSummary(data) {
    const profile = data.profile || {};
    const incomeKnown = Number(profile.income) > 0;
    const cards = [
        { title: "Income", value: incomeKnown ? Alfred.formatCurrency(profile.income) : "Not known", copy: incomeKnown ? "Each month" : "Add or confirm your income in Settings" },
        { title: "Spent a month", value: Number(profile.monthly_expenses) > 0 ? Alfred.formatCurrency(profile.monthly_expenses) : "Not known", copy: Number(profile.monthly_expenses) > 0 ? "From your recent months" : "Add your spending first" },
        { title: "Left each month", value: incomeKnown ? Alfred.formatCurrency(profile.monthly_savings || 0) : "Not known", copy: incomeKnown ? `${Alfred.formatNumber(profile.savings_rate || 0)}% of your income` : "Needs your income" },
        { title: "Loan payments", value: incomeKnown ? `${Alfred.formatNumber(profile.dti_ratio || 0)}%` : "Not known", copy: `${Alfred.formatCurrency(profile.total_emi || 0)} a month, as a share of income` },
    ];

    Alfred.setHTML(document.getElementById("recommendationSummaryCards"), cards.map(card => `
        <article class="metric-card">
            <p class="metric-kicker">${card.title}</p>
            <h2 class="metric-value">${card.value}</h2>
            <p class="metric-caption">${card.copy}</p>
        </article>
    `).join(""));
}

function renderInvestmentRecommendations(data) {
    const items = data.recommendations || [];
    const profile = data.your_profile || {};
    document.getElementById("recommendationSplitCopy").textContent = Number(profile.available_amount) > 0
        ? `${Alfred.formatCurrency(profile.available_amount)}${profile.amount_source === "entered" ? "" : " (half of what you can save in a month)"} shared out for ${{conservative: "a careful", moderate: "a middle", aggressive: "a bold"}[profile.risk_appetite] || "your"} level of risk. Kinds of investment, not named products.`
        : "Enter an amount to see how it could be shared out. Kinds of investment, not named products.";
    const returns = [...new Set(items.map(item => item.expected_return_status || "Not available"))];
    Alfred.setHTML(document.getElementById("recommendationInvestmentsList"), items.length ? items.map(item => `
        <div class="mini-card d-flex justify-content-between align-items-start gap-3">
            <div>
                <div class="fw-semibold">${Alfred.escapeHtml(item.investment.name)}</div>
                <div class="muted small">${Alfred.escapeHtml(item.investment.risk)} risk</div>
            </div>
            <div class="text-end">
                <strong>about ${Alfred.formatNumber(item.suggested_allocation, 0)}%</strong>
                ${Number(item.suggested_amount) > 0 ? `<div class="muted small">${Alfred.formatCurrency(item.suggested_amount)}</div>` : ""}
            </div>
        </div>
    `).join("") + `<p class="muted small mb-0">Expected return: ${returns.map(text => `<span data-expected-return>${Alfred.escapeHtml(text)}</span>`).join(" ")}</p>`
        : `<div class="empty-state">Nothing to suggest yet.</div>`);
}

function renderInsuranceRecommendations(data) {
    const items = data.recommendations || [];
    Alfred.setHTML(document.getElementById("recommendationInsuranceList"), items.length ? items.map(item => `
        <div class="mini-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div class="fw-semibold">${Alfred.escapeHtml(item.insurance.name)}</div>
                <span class="${item.is_essential ? "status-pill status-guarded" : "chip-neutral"}">${item.is_essential ? "worth having" : "Optional"}</span>
            </div>
            <div class="muted small mt-1">${Alfred.escapeHtml(item.match_reason)}</div>
        </div>
    `).join("") + `<p class="muted small mb-0">Price: ${[...new Set(items.map(item => item.insurance.quote_status || "Not available"))].map(text => `<span data-premium-status>${Alfred.escapeHtml(text)}</span>`).join(" ")}</p>`
        : `<div class="empty-state">Nothing to suggest yet.</div>`);
}

function renderGrounding(grounding) {
    const evidenceTarget = document.getElementById("recommendationGroundingEvidence");
    const modules = grounding.modules || [];
    const notes = grounding.notes || [];
    const evidence = grounding.evidence || [];
    const moduleSummaries = modules.map(item => {
        const itemFreshness = item.freshness || {};
        return `${item.label || item.key}: ${Alfred.formatNumber(itemFreshness.fresh_records || 0, 0)} of ${Alfred.formatNumber(itemFreshness.tracked_records || 0, 0)} public sources are up to date`;
    });
    const entries = [
        ...notes.map(note => ({ note })),
        ...moduleSummaries.map(note => ({ note })),
        ...evidence.map(item => ({ proof: item })),
    ];
    Alfred.setHTML(evidenceTarget, entries.length
        ? entries.map(item => {
            if (item.note) {
                return `<li class="insight-item">${Alfred.escapeHtml(item.note)}</li>`;
            }
            const proof = item.proof || {};
            return `<li class="insight-item"><strong>${Alfred.escapeHtml(proof.source_name || proof.title || "Evidence")}</strong>: ${Alfred.escapeHtml(proof.summary || "")}${proof.source_url ? ` <a href="${Alfred.safeHref(proof.source_url)}" target="_blank" rel="noopener">Open the source</a>` : ""}</li>`;
        }).join("")
        : `<li class="insight-item">No public sources are used yet.</li>`);
}

function submitRecommendationFilters(event) {
    event.preventDefault();
    const query = new URLSearchParams(new FormData(event.currentTarget)).toString();
    loadRecommendations(query);
}
