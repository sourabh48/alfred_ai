let dashboardMonthlyChart;
let arrived = false;
let dashboardCategoryChart;
let netWorthChart;

document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("dashboardRoot")) {
        return;
    }

    loadDashboard();
    Alfred.enableLiveRefresh("dashboard-live", loadDashboard, { rootId: "dashboardRoot" });
});

// Career follow-ups load on their own: a Career failure never hides the finance dashboard.
function loadCareerFollowUpReminder() {
    const target = document.getElementById("dashboardCareerFollowUps");
    return Alfred.fetchJSON("/api/career/follow-ups/").then(data => {
        const due = data.due || [];
        target.dataset.checkedOn = data.today || "";
        target.hidden = !due.length;
        if (!due.length) { target.replaceChildren(); return; }
        const rows = due.slice(0, 5).map(item => `<li>${Alfred.escapeHtml(item.job_title || "Role")} · ${Alfred.escapeHtml(item.company || "Company not recorded")} · due ${Alfred.escapeHtml(item.due_on)}</li>`).join("");
        Alfred.setHTML(target, `<strong>Career follow-ups due (${due.length})</strong><ul class="mb-1">${rows}</ul>
            <a class="alert-link" href="/career/">Open Career</a> to mark one as sent after you send it. ALFRED never sends on its own.`);
    }).catch(() => { target.hidden = true; });
}

function loadDashboard() {
    loadCareerFollowUpReminder();
    loadNetWorth();
    Alfred.setPageBusy("dashboardRoot", true, { label: "Loading dashboard intelligence" });
    return Alfred.fetchJSON("/api/expenses/dashboard/")
        .then(renderDashboard)
        .then(() => Alfred.clearPageAlert("dashboardRoot"))
        .catch(error => {
            Alfred.upsertPageAlert("dashboardRoot", error.message, "danger");
        })
        .finally(() => Alfred.setPageBusy("dashboardRoot", false));
}

// One figure a day, saved by ALFRED in the background. It loads on its own, so a failure here never hides the rest.
function loadNetWorth() {
    const text = document.getElementById("netWorthText"), box = document.getElementById("netWorthBox");
    return Alfred.fetchJSON("/api/expenses/net-worth/").then(({ days, changes }) => {
        const drawn = days.length > 1;
        if (!days.length) text.textContent = "Nothing is saved yet. ALFRED saves your net worth once a day, starting within an hour of your first account, investment, loan or card.";
        else if (!drawn) text.textContent = `The first day saved is ${Alfred.formatDate(days[0].day)}. The line appears once a second day is saved; earlier days are not known.`;
        else {
            const partial = new Set(days.filter(row => row.missing.length).map(row => row.day)), when = day => `${Alfred.formatDate(day)}${partial.has(day) ? " (partial)" : ""}`;
            const moves = changes.map(({ since, to, amount }) => Number(amount)
                ? `${Number(amount) > 0 ? "up" : "down"} ${Alfred.formatCurrency(Math.abs(Number(amount)))} from ${when(since)} to ${when(to)}`
                : `no change from ${when(since)} to ${when(to)}`).join("; ");
            text.textContent = `${moves ? `Net worth: ${moves}. ` : ""}The line starts on ${Alfred.formatDate(days[0].day)}, the first day saved; earlier days are not known. Days when ALFRED was not running are left out. Adding or correcting a record also moves the line.${partial.size ? " Dashed parts are partial days." : ""}`;
        }
        renderPartialDays(days);
        box.hidden = !drawn;
        const table = document.querySelector('details.chart-table[data-chart="netWorthChart"]');
        if (table) table.hidden = !drawn;
        if (!drawn) return;
        const series = (label, key) => ({ label, data: days.map(row => row[key] === null ? null : Number(row[key])), tension: 0,
            segment: { borderDash: ctx => days[ctx.p0DataIndex]?.missing.length || days[ctx.p1DataIndex]?.missing.length ? [5, 4] : undefined } });
        netWorthChart = Alfred.renderChart(netWorthChart, document.getElementById("netWorthChart"), {
            type: "line",
            data: { labels: days.map(row => `${Alfred.formatDate(row.day)}${row.missing.length ? " (partial)" : ""}`),
                datasets: [series("Net worth", "net"), series("What you own", "owned"), series("What you owe", "owed")] },
            options: { responsive: true, plugins: { legend: { position: "bottom" } },
                scales: { x: { ticks: { maxRotation: 0, maxTicksLimit: 8, autoSkipPadding: 60, callback(value) { return this.getLabelForValue(value).replace(" (partial)", ""); } } } } },
        });
    }).catch(error => { text.textContent = error.message || "The saved days could not be read. Nothing was changed."; });
}

// Partial days that lack the same things in a row are said once.
function renderPartialDays(days) {
    const runs = [];
    days.forEach((row, index) => {
        const why = row.missing.join("; "), last = runs[runs.length - 1];
        if (!why) return;
        if (last && last.why === why && last.end === index - 1) { last.end = index; return; }
        runs.push({ why, start: index, end: index });
    });
    const span = run => run.start === run.end ? Alfred.formatDate(days[run.start].day) : `${Alfred.formatDate(days[run.start].day)} to ${Alfred.formatDate(days[run.end].day)}`;
    const latest = runs.length && runs[runs.length - 1].end === days.length - 1 ? runs.pop() : null;
    Alfred.setHTMLIfChanged(document.getElementById("netWorthPartial"), `
        ${latest ? `<p class="small mb-0 mt-2"><strong>Partial: ${span(latest)}.</strong> Left out: ${Alfred.escapeHtml(latest.why)}.</p>` : ""}
        ${runs.length ? `<details class="small mt-2"><summary>Earlier partial days</summary><ul class="mb-0">${runs.reverse().map(run => `<li>${span(run)}. Left out: ${Alfred.escapeHtml(run.why)}.</li>`).join("")}</ul></details>` : ""}`);
}

function renderDashboard(data) {
    renderHero(data.summary, data.behavior);
    renderSummaryCards(data.summary, data.loan_portfolio, data.charts.trends || {});
    renderFocusStrip(data.summary, data.loan_portfolio, data.baseline || {});
    renderMonthlyChart(data.charts);
    renderCategoryChart(data.charts);
    renderBehavior(data.summary, data.behavior);
    renderRecurring(data.recurring_commitments);
    renderStress(data.behavior, data.spike_days);
    // The cards above only have their height now, so a link to a section lands on it here, once.
    if (!arrived && location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView({ block: "start" });
    arrived = true;
}

function renderFocusStrip(summary, loanPortfolio, baseline) {
    const target = document.getElementById("dashboardFocusStrip");
    if (!target) {
        return;
    }
    const homeSummary = loanPortfolio.home_ownership_summary || {};

    const items = [
        {
            label: "Left this month",
            value: Alfred.formatCurrency(summary.current_month_net),
            meta: `${summary.reference_month}: money received minus money out, from your transactions only`,
            tone: summary.current_month_net >= 0 ? "success" : "danger",
        },
        {
            label: "EMIs, share of income",
            value: baseline.monthly_income > 0 ? Alfred.formatPercent(baseline.loan_dti) : "—",
            meta: "Active loan EMIs against your monthly income; no rent or card bills",
            tone: "primary",
        },
        {
            label: "Share of income kept",
            value: summary.history_income > 0 ? Alfred.formatPercent(summary.savings_rate) : "—",
            meta: "All recorded months; money you invest counts as kept",
            tone: "good",
        },
    ];
    if (Number(homeSummary.positions || 0) > 0) {
        items.push({
            label: "Home Equity",
            value: Alfred.formatCurrency(homeSummary.equity_built_total || 0),
            meta: `Upfront cash ${Alfred.formatCurrency(homeSummary.upfront_cash_invested_total || 0)}`,
            tone: "good",
        });
    }

    Alfred.setHTML(document.getElementById("dashboardFocusStrip"), items.map(item => `
        <article class="dashboard-focus-card dashboard-focus-${item.tone}">
            <div class="dashboard-focus-label">${item.label}</div>
            <div class="dashboard-focus-value">${Alfred.escapeHtml(String(item.value))}</div>
            <div class="dashboard-focus-meta">${Alfred.escapeHtml(item.meta)}</div>
        </article>
    `).join(""));
}

const REVIEW_LINK = "/expenses/?classification=other#timelineFilterForm";  // large or unclear Other debits are the ones held for review

function renderHero(summary, behavior) {
    const scoreRing = document.getElementById("healthScoreRing");
    const needsReview = Number(summary.history_review_required || 0) > 0;
    const hasScore = summary.transactions && !needsReview;
    scoreRing.style.setProperty("--score", hasScore ? Math.round(summary.financial_health_score || 0) : 0);
    document.getElementById("healthScoreValue").textContent = hasScore ? Math.round(summary.financial_health_score || 0) : "—";
    document.getElementById("healthParts").hidden = !hasScore;
    for (const name of ["stability_score", "discipline_score", "liquidity_score"]) document.getElementById(`healthPart_${name}`).textContent = Math.round(summary[name] || 0);
    document.getElementById("healthPart_calm").textContent = Math.round(100 - (summary.stress_score || 0));
    document.getElementById("healthRiskPill").className = `status-pill ${needsReview ? "status-guarded" : statusClass(summary.risk_level)}`;
    const pill = document.getElementById("healthRiskPill");
    if (needsReview) {
        const link = document.createElement("a");
        link.href = REVIEW_LINK; link.className = "text-reset"; link.textContent = "Review transactions first";
        pill.replaceChildren(link);
    } else pill.textContent = summary.transactions ? `${summary.risk_level} estimated risk` : "No data";
    document.getElementById("dashboardPersonality").textContent = needsReview ? "Your spending pattern shows after that review." : behavior.personality;
    document.getElementById("dashboardReferenceMonth").textContent = summary.reference_month;
    document.getElementById("dashboardPeriodNote").textContent = summary.transactions
        ? `Showing ${summary.reference_month}, the latest month with recorded transactions. Rates below cover all recorded months.`
        : "No transactions yet. Add expenses or import a bank statement to see your totals.";
    const review = document.getElementById("dashboardReviewNotice");
    const amount = Number(summary.current_month_review_required || 0);
    review.hidden = amount <= 0;
    review.textContent = `${Alfred.formatCurrency(amount)} in debits needs review and is excluded from these totals. Cash left may be lower until you give them a category. `;
    const fix = document.createElement("a");
    fix.href = REVIEW_LINK; fix.className = "alert-link"; fix.textContent = "Review them now";
    review.append(fix);
}

function renderSummaryCards(summary, loanPortfolio, trends) {
    const cards = [
        {
            kicker: "Living costs",
            value: Alfred.formatCurrency(summary.current_month_expense),
            caption: `${summary.reference_month}; day-to-day spending, including rent`,
            trend: Alfred.trendRow(trends.expense, "Living costs"),
        },
        {
            kicker: "Money received",
            value: Alfred.formatCurrency(summary.current_month_income),
            caption: `${summary.reference_month}; salary and other credits in your transactions (not your stated income)`,
            trend: Alfred.trendRow(trends.income, "Money received"),
        },
        {
            kicker: "Money out",
            value: Alfred.formatCurrency(summary.current_month_outflow || 0),
            caption: "Spending, EMIs, investments and card payments you confirmed",
            trend: Alfred.trendRow(trends.outflow, "Money out"),
        },
        {
            kicker: "Loan balance",
            value: Alfred.formatCurrency(loanPortfolio.manual_total_outstanding),
            caption: `${loanPortfolio.active_loans} active loan${loanPortfolio.active_loans === 1 ? "" : "s"}`,
        },
    ];
    Alfred.setHTML(document.getElementById("dashboardSummaryCards"), cards.map(card => `
        <article class="metric-card">
            <p class="metric-kicker">${card.kicker}</p>
            <h2 class="metric-value">${card.value}</h2>
            <p class="metric-caption">${card.caption}</p>
            ${card.trend || ""}
        </article>
    `).join(""));
}

function renderMonthlyChart(charts) {
    const ctx = document.getElementById("dashboardMonthlyChart");
    dashboardMonthlyChart = Alfred.renderChart(dashboardMonthlyChart, ctx, {
        data: {
            labels: charts.monthly_labels,
            datasets: [
                {
                    type: "bar",
                    label: "Expenses",
                    data: charts.monthly_expense_values,
                },
                {
                    type: "bar",
                    label: "Loans",
                    data: charts.monthly_loan_values,
                },
                {
                    type: "bar",
                    label: "Card payments",
                    data: charts.monthly_credit_card_payment_values || [],
                },
                {
                    type: "bar",
                    label: "Investments",
                    data: charts.monthly_investment_values || [],
                },
                {
                    type: "bar",
                    label: "Other",
                    data: charts.monthly_other_values,
                },
                {
                    type: "line",
                    label: "Income",
                    data: charts.monthly_income_values,
                    borderWidth: 3,
                    tension: 0.3,
                },
            ],
        },
        options: {
            responsive: true,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: { position: "bottom" },
            },
            scales: {
                x: { stacked: true },
                y: { stacked: true, beginAtZero: true },
            },
        },
    });
}

function renderCategoryChart(charts) {
    const ctx = document.getElementById("dashboardCategoryChart");
    // The server sends the six biggest categories, what the rest add up to, and every share of the full total.
    const rest = Number(charts.category_rest || 0) > 0;
    const labels = rest ? [...charts.category_labels, "Everything else"] : charts.category_labels;
    const values = rest ? [...charts.category_values, charts.category_rest] : charts.category_values;
    const shares = [...(charts.category_shares || []), charts.category_rest_share];
    dashboardCategoryChart = Alfred.renderChart(dashboardCategoryChart, ctx, {
        type: "doughnut",
        data: {
            labels,
            datasets: [{
                data: values,
                borderWidth: 0,
                alfredCentre: values.length && charts.category_total != null ? { text: Alfred.formatCurrency(charts.category_total), label: "all recorded" } : null,
            }],
        },
        options: {
            plugins: { legend: { display: false } },  // the list below is the legend, with amounts and shares
            cutout: "76%",
        },
    });

    Alfred.setHTML(document.getElementById("dashboardCategoryList"), labels.map((label, index) => `
        <div class="d-flex justify-content-between align-items-center py-2 border-top">
            <span class="d-flex align-items-center"><span class="${Alfred.sliceDotClass(label, index)}"></span>${Alfred.escapeHtml(label)}</span>
            <strong>${Alfred.formatCurrency(values[index])}<span class="category-share">${shares[index] == null ? "—" : `${Math.round(shares[index])}%`}</span></strong>
        </div>
    `).join(""));
}

function renderBehavior(summary, behavior) {
    const measured = score => summary.transactions && !Number(summary.history_review_required || 0) ? `${Math.round(score)}/100` : "—";
    const readable = key => behavior.signature_readability?.[key] || { label: "No pattern yet", summary: "Needs more months of history." };
    const cards = [
        { kicker: "Spent on extras", value: Alfred.formatPercent(summary.discretionary_ratio), caption: "Shopping, eating out and similar, as a share of what goes out." },
        { kicker: "Spending stability", value: summary.transactions ? `${Math.round(summary.stability_score)}/100` : "—", caption: "Estimated from how much monthly spending changes." },
        { kicker: "Spending discipline", value: measured(summary.discipline_score), caption: "From your savings, extras and debt payments." },
        { kicker: "Money cushion", value: measured(summary.liquidity_score), caption: "From your savings rate and loan payments." },
        { kicker: "Money pressure", value: measured(summary.stress_score), caption: "Higher means more strain from debt, uneven months and big days." },
        { kicker: "Month-to-month change", value: readable("volatility").label, caption: readable("volatility").summary },
        { kicker: "Costliest against cheapest month", value: readable("spike_factor").label, caption: readable("spike_factor").summary },
    ];

    const missing = cards.filter(card => card.value === "—"), note = document.getElementById("dashboardHabitsMissing");
    note.hidden = !missing.length;
    if (missing.length) Alfred.setHTML(note, `Not known yet: ${missing.map(card => card.kicker.toLowerCase()).join(", ")}. ${summary.transactions
        ? 'Some payments still need a category. <a href="/expenses/?classification=other#timelineFilterForm">Review them</a>'
        : '<a href="/data-sources/">Add your transactions</a> to see them.'}`);
    Alfred.setHTML(document.getElementById("dashboardBehaviorCards"), cards.filter(card => !missing.includes(card)).map(card => `
        <div class="metric-card">
            <p class="metric-kicker">${card.kicker}</p>
            <div class="metric-value">${card.value}</div>
            <p class="metric-caption">${card.caption}</p>
        </div>
    `).join(""));

    renderList("dashboardSuggestions", [...(behavior.ai_insights || []), behavior.strategy].filter(Boolean), "Import more history to see suggestions.");
    renderList("dashboardSmallDetails", behavior.minute_details, "ALFRED needs more history to spot small habits.");
}

function renderRecurring(items) {
    const target = document.getElementById("dashboardRecurring");
    if (!items.length) {
        Alfred.setHTML(target, `<div class="detail-item">These show after a payment repeats for a few months.</div>`);
        return;
    }

    Alfred.setHTML(target, items.map(item => `
        <div class="detail-item mb-2">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.merchant)}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.category)} • seen ${item.count} times</div>
                </div>
                <strong>${Alfred.formatCurrency(item.average_amount)}</strong>
            </div>
        </div>
    `).join(""));
}

function renderStress(behavior, spikeDays) {
    renderList("dashboardStressDrivers", [...new Set([...(behavior.stress_drivers || []), ...(behavior.pattern_flags || [])])], "Nothing needs your attention.");

    const target = document.getElementById("dashboardSpikeDays");
    if (!spikeDays.length) {
        Alfred.setHTML(target, `<div class="detail-item">No day stands out.</div>`);
        return;
    }

    Alfred.setHTML(target, spikeDays.map(item => `
        <div class="detail-item mb-2">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.formatDate(item.date)}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.driver)}</div>
                </div>
                <strong>${Alfred.formatCurrency(item.amount)}</strong>
            </div>
        </div>
    `).join(""));
}

function renderList(elementId, items, emptyCopy) {
    const target = document.getElementById(elementId);
    if (!items.length) {
        Alfred.setHTML(target, `<li class="insight-item">${Alfred.escapeHtml(emptyCopy)}</li>`);
        return;
    }

    Alfred.setHTML(target, items.map(item => `<li class="insight-item">${Alfred.escapeHtml(item)}</li>`).join(""));
}

function statusClass(level) {
    const normalized = String(level || "").toLowerCase();
    if (normalized === "high") {
        return "status-high";
    }
    if (normalized === "guarded") {
        return "status-guarded";
    }
    if (normalized === "low") {
        return "status-low";
    }
    return "status-stable";
}

// Money overview > Totals for dates you choose: every figure is the server's (the Spending list's filtered totals for the range).
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("dateTotalsForm");
    if (!form) return;
    const status = document.getElementById("dateTotalsStatus"), cards = document.getElementById("dateTotalsCards");
    const rangeQuery = () => new URLSearchParams(Object.entries({ date_from: form.elements.date_from.value, date_to: form.elements.date_to.value })
        .filter(([, value]) => value));
    async function show(quiet = false) {
        const range = rangeQuery();
        if (!quiet) status.textContent = "Working out the totals…";
        cards.setAttribute("aria-busy", "true");
        try {
            const data = await Alfred.fetchJSON(`/api/expenses/timeline/?limit=10${range.toString() ? `&${range}` : ""}`);
            const meta = data.timeline_meta || {}, money = value => Alfred.formatCurrency(Number(value || 0));
            const tiles = [["Income", meta.filtered_income_total], ["All money in", meta.filtered_credit_total], ["Money out", meta.filtered_outflow_total], ["Spending", meta.filtered_expense_total],
                ["Loan payments", meta.filtered_loan_total], ["Investments", meta.filtered_investment_total], ["Card bills", meta.filtered_card_payment_total]];
            Alfred.setHTML(cards, tiles.map(([label, value]) => `<div class="date-total"><p class="metric-kicker mb-1">${label}</p>
                <p class="date-total-value mb-0">${money(value)}</p></div>`).join(""));
            const count = Number(meta.total_matching_count || 0);
            const span = `${meta.date_from ? Alfred.formatDate(meta.date_from) : "your first record"} to ${meta.date_to ? Alfred.formatDate(meta.date_to) : "today"}`;
            status.textContent = count ? `${Alfred.formatNumber(count, 0)} transactions from ${span}. Other currencies are kept out of these rupee totals.`
                : `No transactions from ${span}.`;
            document.getElementById("dateTotalsList").href = `/expenses/${range.toString() ? `?${range}` : ""}#timelineFilterForm`;
            document.getElementById("dateTotalsCsv").href = `/api/expenses/export/${range.toString() ? `?${range}` : ""}`;
        } catch (error) {
            cards.replaceChildren();
            status.textContent = error.message || "The totals could not be worked out. Nothing was changed.";
        } finally {
            cards.removeAttribute("aria-busy");
        }
    }
    form.addEventListener("submit", event => { event.preventDefault(); show(); });
    form.elements.date_from.addEventListener("change", () => { form.elements.date_to.min = form.elements.date_from.value; });
    form.querySelectorAll("[data-date-preset]").forEach(button => button.addEventListener("click", () => {
        const range = Alfred.dateRangePreset(button.dataset.datePreset);
        form.elements.date_from.value = range.date_from;
        form.elements.date_to.value = range.date_to;
        show();
    }));
    const start = Alfred.dateRangePreset("month");
    form.elements.date_from.value = start.date_from;
    form.elements.date_to.value = start.date_to;
    show();
    Alfred.enableLiveRefresh("date-totals-live", () => show(true), { rootId: "dateTotals" });  // a background import updates them quietly
});
