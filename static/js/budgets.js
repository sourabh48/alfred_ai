let budgetForecastChart;

document.addEventListener("DOMContentLoaded", () => {
    const thisMonth = new URLSearchParams(Alfred.dateRangePreset("month"));
    const monthLink = document.getElementById("budgetMonthTransactions");
    if (monthLink) monthLink.href = `/expenses/?${thisMonth}#timelineFilterForm`;
    if (!document.getElementById("budgetRoot")) {
        return;
    }

    document.getElementById("budgetPlanForm").addEventListener("submit", submitBudgetPlan);
    document.getElementById("savingsGoalForm").addEventListener("submit", submitSavingsGoal);
    document.getElementById("savingsGoalCancel").addEventListener("click", stopEditingSavingsGoal);
    document.getElementById("savingsGoalCurrency").addEventListener("change", suggestSavedFromBank);
    document.getElementById("savingsGoalSaved").addEventListener("input", event => { event.target.dataset.typed = "1"; });
    loadSavingsGoals();
    document.getElementById("declaredItemForm")?.addEventListener("submit", submitDeclaredItem);
    document.getElementById("declaredKind")?.addEventListener("change", showDeclaredPayment);
    showDeclaredPayment();
    loadFinancialProfile();
    suggestSavedFromBank();
    setBudgetMonthDefault();
    loadBudgetDashboard();
    Alfred.enableLiveRefresh("budget-live", loadBudgetDashboard, { rootId: "budgetRoot" });
});

let budgetCurrency = "INR";  // FIN-15: the active plan's currency; its spend is in the same currency
const planMoney = value => Alfred.formatCurrency(value, budgetCurrency);

function loadBudgetDashboard(options = {}) {
    return Alfred.fetchJSON("/api/budgets/dashboard/")
        .then(data => {
            budgetCurrency = data.summary.currency || "INR";
            renderBudgetHero(data.summary, data.plan);
            renderBudgetSummary(data.summary, data.daily_affordability || {});
            renderBudgetForecast(data.forecast || [], data.forecast_evidence || {});
            renderBudgetAffordability(data.daily_affordability || {});
            renderBudgetCategories(data.budgets || []);
            renderBudgetSuggestions(data.ai_suggestions || []);
            renderBudgetHistory(data.budget_history || []);
            if (!options.live) {
                hydrateBudgetForm(data.plan, data.summary.month);
            }
            if (data.unavailable_sections?.length) {
                Alfred.upsertPageAlert("budgetRoot", `Some guidance is unavailable: ${data.unavailable_sections.join(", ")}. Your saved budget is preserved.`, "warning");
            } else {
                Alfred.clearPageAlert("budgetRoot");
            }
        })
        .catch(error => {
            Alfred.upsertPageAlert("budgetRoot", error.message, "danger");
        });
}

function renderBudgetHero(summary, plan) {
    document.getElementById("budgetPlanValue").textContent = planMoney(summary.total_budget);
    document.getElementById("budgetRemainingValue").textContent = planMoney(summary.total_remaining);
    document.getElementById("budgetMonthLabel").textContent = plan ? `Plan for ${plan.month}` : summary.month;
}

function renderBudgetSummary(summary, affordability) {
    const cards = [
        { title: "Living Spend", value: planMoney(summary.total_spent), copy: summary.percent_used == null ? "No positive budget for utilization" : `${Alfred.formatPercent(summary.percent_used)} of flexible budget used`,
          calc: summary.percent_used == null ? [] : [`${planMoney(summary.total_spent)} spent ÷ ${planMoney(summary.total_budget)} flexible budget = ${Alfred.formatPercent(summary.percent_used)}`] },
        { title: "Housing + Loan EMIs", value: Alfred.formatCurrency(summary.fixed_obligations), copy: "Reserved separately from flexible spending" },
        { title: "Daily budget guide", value: affordability.safe_daily_spend == null ? "Unavailable" : Alfred.formatCurrency(affordability.safe_daily_spend), copy: `${affordability.days_remaining || 0} days left, including today`,
          calc: affordability.safe_daily_spend == null ? [] : [`${Alfred.formatCurrency(affordability.remaining_budget)} of this month's budget left ÷ ${Number(affordability.days_remaining || 0)} days = ${Alfred.formatCurrency(affordability.safe_daily_spend)} a day`, ...(Number(affordability.remaining_budget) < 0 ? ["The budget is already used up, so the guide shows ₹0.00 rather than a negative amount."] : [])] },
    ];

    Alfred.setHTML(document.getElementById("budgetSummaryCards"), cards.map(card => `
        <article class="metric-card">
            <p class="metric-kicker">${card.title}</p>
            <h2 class="metric-value">${card.value}</h2>
            <p class="metric-caption">${card.copy}</p>
            ${Alfred.calcDetails(card.calc)}
        </article>
    `).join(""));
}

function renderBudgetForecast(items, evidence) {
    const canvas = document.getElementById("budgetForecastChart");
    const uncertainty = evidence.uncertainty || {};
    const backtest = evidence.backtest || {};
    const assumptionsOpen = document.querySelector('#budgetForecastEvidence details')?.open || false;
    const checked = backtest.status === "OBSERVED_ERROR", months = count => `${Alfred.formatNumber(count, 0)} month${count === 1 ? "" : "s"}`;
    const income = backtest.income || {};
    // How far off the same method was on the person's own past months, next to the plainest guess there is.
    const track = checked ? `<p data-forecast-track>Checked on your last ${months(backtest.samples)}: living costs were off by ${Alfred.formatCurrency(backtest.mae)} a month on average${backtest.error_percent == null ? "" : `, about ${Alfred.formatNumber(backtest.error_percent, 0)}% of a usual month`}. Just repeating the month before would have been off by ${Alfred.formatCurrency(backtest.repeat_last_month_mae)}${backtest.repeat_last_month_mae < backtest.mae ? ", so on your records this estimate did worse than that" : ""}.${backtest.samples < 6 ? " That is too few months to judge it." : ""}</p>` : "";
    Alfred.setHTML(document.getElementById("budgetForecastEvidence"), `
        <p>${items.length ? "A rough guide from your recent months, not a promise" : "Forecast unavailable: add your income and one full month of spending first"}.</p>
        ${track}
        <details ${assumptionsOpen ? "open" : ""}><summary>How this estimate is made</summary>
        <p>Planning estimate as of ${Alfred.escapeHtml(evidence.as_of || "unavailable")}. Not calibrated.</p>
        <p>${Alfred.escapeHtml(evidence.method || "Forecast evidence is unavailable.")}</p>
        <p>${uncertainty.status === "HISTORICAL_RANGE" ? `Historical monthly living-spend range: ${Alfred.formatCurrency(uncertainty.expense_low)} to ${Alfred.formatCurrency(uncertainty.expense_high)}.` : "Uncertainty range unavailable: fewer than three completed recorded months."} ${Alfred.escapeHtml(uncertainty.method || "No calibrated prediction interval is available.")}</p>
        <p>${backtest.status === "OBSERVED_ERROR" ? `Walk-forward spending error (MAE): ${Alfred.formatCurrency(backtest.mae)} across ${Alfred.formatNumber(backtest.samples, 0)} held-out recorded months. The previous three-month range contained the actual month in ${Alfred.formatNumber(backtest.range_hits, 0)} of ${Alfred.formatNumber(backtest.samples, 0)}. This does not establish future forecast accuracy.` : "Chronological backtest unavailable: at least four completed recorded months are needed."}</p>
        ${checked ? `<div class="table-responsive"><table class="table table-alfred table-sm mb-2"><caption class="small">Past months: what the estimate would have said, using only the months before</caption>
            <thead><tr><th scope="col">Month</th><th scope="col" class="text-end">Estimate</th><th scope="col" class="text-end">Spent</th></tr></thead>
            <tbody>${(backtest.holdouts || []).map(row => `<tr><td>${Alfred.escapeHtml(row.month)}</td><td class="text-end">${Alfred.formatCurrency(row.predicted_expense)}</td><td class="text-end">${Alfred.formatCurrency(row.actual_expense)}</td></tr>`).join("")}</tbody></table></div>
        ${(backtest.further_ahead || []).map(row => `<p>${Alfred.formatNumber(row.months, 0)} months ahead it was off by ${Alfred.formatCurrency(row.mae)} on average (${months(row.samples)} checked).</p>`).join("")}` : ""}
        ${income.assumed == null || !income.months ? "" : `<p>Income: the estimate uses ${Alfred.formatCurrency(income.assumed)} a month. ${income.recorded ? `Your records show income in ${Alfred.formatNumber(income.recorded, 0)} of the last ${months(income.months)}, ${Alfred.formatCurrency(income.mae)} away from that on average.` : `None of the last ${months(income.months)} has recorded income to check it against.`}</p>`}
            <ul>${(evidence.assumptions || []).map(item => `<li>${Alfred.escapeHtml(item)}</li>`).join("")}</ul>
            <ul>${(evidence.observations || []).map(row => `<li>${Alfred.escapeHtml(row.month)}: ${Alfred.formatCurrency(row.living_spend)}</li>`).join("") || "<li>No completed recorded living-spend months.</li>"}</ul>
        </details>`);
    canvas.hidden = !items.length;
    if (!items.length) return;
    budgetForecastChart = Alfred.renderChart(budgetForecastChart, canvas, {
        data: {
            labels: items.map(item => item.month),
            datasets: [
                {
                    type: "bar",
                    label: "Estimated living costs",
                    data: items.map(item => item.predicted_expense || 0),
                },
                {
                    type: "line",
                    label: "Income left before investments",
                    data: items.map(item => item.predicted_savings || 0),
                    borderDash: [7, 5],  // dashed: an estimate, not recorded
                    fill: true,
                    tension: 0.3,
                },
            ],
        },
        options: {
            responsive: true,
            plugins: { legend: { position: "bottom" } },
        },
    });
}

function renderBudgetAffordability(affordability) {
    const panel = document.getElementById("budgetAffordabilityPanel");
    Alfred.setHTML(panel, [
        ["Remaining Budget", affordability.remaining_budget == null ? "Unavailable" : Alfred.formatCurrency(affordability.remaining_budget)],
        ["Days Remaining", Alfred.formatNumber(affordability.days_remaining, 0)],
        ["Today's Spend", Alfred.formatCurrency(affordability.today_spending)],
        ["Average Daily Spend", Alfred.formatCurrency(affordability.avg_daily_spending)],
    ].map(([label, value]) => `
        <div class="data-row">
            <div class="data-label">${label}</div>
            <div class="data-value">${value}</div>
        </div>
    `).join(""));

    const tones = {
        GOOD: "status-stable",
        WARNING: "status-guarded",
        OVER_BUDGET: "status-high",
        PLAN_ONLY: "status-guarded",
        UNAVAILABLE: "status-guarded",
    };
    Alfred.setHTML(document.getElementById("budgetDailyStatus"), `
        <div class="d-flex justify-content-between align-items-center flex-wrap gap-3">
            <span class="status-pill ${tones[affordability.status] || "status-stable"}">${Alfred.escapeHtml(affordability.status || "UNKNOWN")}</span>
            <span>${Alfred.escapeHtml(affordability.message || "No affordability signal yet.")}</span>
        </div>
    `);
}

function renderBudgetCategories(items) {
    const body = document.getElementById("budgetCategoryBody");
    if (!items.length) {
        Alfred.setHTML(body, `<tr><td colspan="5" class="text-center muted py-4">No category signals yet. Add a budget and some expenses first.</td></tr>`);
        return;
    }

    Alfred.setHTML(body, items.map(item => `
        <tr>
            <td>
                <div class="fw-semibold">${Alfred.escapeHtml(item.label)}</div>
                <div class="muted small">Monthly average ${Alfred.formatCurrency(item.historical_avg)}</div>
            </td>
            <td class="text-end">${planMoney(item.limit)}</td>
            <td class="text-end">${planMoney(item.spent)}</td>
            <td class="text-end ${item.remaining < 0 ? "text-danger" : ""}">${planMoney(item.remaining)}</td>
            <td class="text-end"><span class="status-pill ${categoryTone(item.status)}">${item.percent_used == null ? "—" : Alfred.formatPercent(item.percent_used)}</span></td>
        </tr>
    `).join(""));
}

function renderBudgetSuggestions(items) {
    const target = document.getElementById("budgetSuggestionList");
    if (!items.length) {
        Alfred.setHTML(target, `<li class="insight-item surface-card">Suggestions show here once your income and spending are recorded.</li>`);
        return;
    }

    Alfred.setHTML(target, items.map(item => `<li class="insight-item surface-card">${Alfred.escapeHtml(item)}</li>`).join(""));
}

function renderBudgetHistory(items) {
    const target = document.getElementById("budgetHistoryList");
    if (!items.length) {
        Alfred.setHTML(target, `<div class="empty-state">No stored budget plans yet.</div>`);
        return;
    }

    Alfred.setHTML(target, items.map(item => `
        <div class="mini-card surface-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.month)}</div>
                    <div class="muted small">Base ${Alfred.formatCurrency(item.base_budget, item.currency || "INR")} • Adjusted ${Alfred.formatCurrency(item.inflation_adjusted, item.currency || "INR")}</div>
                </div>
                <strong>${Alfred.formatCurrency(item.spent, item.currency || "INR")}</strong>
            </div>
        </div>
    `).join(""));
}

function hydrateBudgetForm(plan, month) {
    if (!plan) {
        document.getElementById("budgetPlanForm").month.value = month;
        return;
    }

    const form = document.getElementById("budgetPlanForm");
    form.month.value = plan.month;
    form.base_budget.value = plan.base_budget;
    form.inflation_adjusted.value = plan.inflation_adjusted;
    form.currency.value = plan.currency || "";
}

function submitBudgetPlan(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    const button = form.querySelector('button[type="submit"]');
    if (button.disabled) return;
    button.disabled = true;

    Alfred.fetchJSON("/api/budgets/", {
        method: "POST",
        body: JSON.stringify(payload),
    })
        .then(() => {
            showBudgetFeedback("Budget plan saved.", "success");
            form.reset();
            setBudgetMonthDefault();
            loadBudgetDashboard();
        })
        .catch(error => showBudgetFeedback(error.message, "danger"))
        .finally(() => { button.disabled = false; });
}

function loadSavingsGoals() {
    return Alfred.fetchJSON("/api/budgets/goals/")
        .then(renderSavingsGoals)
        .catch(error => showSavingsGoalFeedback(error.message, "danger"));
}

let savingsGoals = [];

// Owner 2026-11-20: a new goal starts from the cash ALFRED already knows; the person can change it before saving.
function suggestSavedFromBank() {
    const form = document.getElementById("savingsGoalForm");
    const saved = document.getElementById("savingsGoalSaved");
    const help = document.getElementById("savingsGoalSavedHelp");
    const currency = document.getElementById("savingsGoalCurrency").value;
    if (form.dataset.editing || saved.dataset.typed || !currency) { help.textContent = ""; return Promise.resolve(); }
    return Alfred.fetchJSON(`/api/budgets/goals/cash/?currency=${encodeURIComponent(currency)}`).then(data => {
        if (form.dataset.editing || saved.dataset.typed) return;
        if (data.amount == null) {
            help.textContent = data.skipped_non_cash
                ? `Your bank balance is not known as cash: ${data.skipped_non_cash} account(s) are marked Investment or Credit. Fix the account type under Expenses, or type what you have saved.`
                : "ALFRED has no bank balance in this currency yet; type what you have saved.";
            return;
        }
        saved.value = data.amount;
        help.textContent = `Filled from the balance of ${data.accounts} bank account(s) in ${data.currency}. Change it if part of that money is for something else.`;
    }).catch(() => { help.textContent = ""; });
}

function editSavingsGoal(id) {
    const goal = savingsGoals.find(item => String(item.id) === String(id));
    const form = document.getElementById("savingsGoalForm");
    if (!goal) return;
    form.dataset.editing = goal.id;
    form.elements.name.value = goal.name;
    form.elements.target_amount.value = goal.target_amount;
    form.elements.currency.value = goal.currency || "";
    form.elements.saved_amount.value = goal.saved_amount;
    form.elements.target_date.value = goal.target_date || "";
    form.querySelector('button[type="submit"]').textContent = "Save changes";
    document.getElementById("savingsGoalCancel").classList.remove("d-none");
    document.getElementById("savingsGoalSavedHelp").textContent = `Editing "${goal.name}".`;
    form.scrollIntoView({ block: "center" });
    form.elements.name.focus();
}

function stopEditingSavingsGoal() {
    const form = document.getElementById("savingsGoalForm");
    delete form.dataset.editing;
    form.reset();
    delete form.elements.saved_amount.dataset.typed;
    form.querySelector('button[type="submit"]').textContent = "Add Goal";
    document.getElementById("savingsGoalCancel").classList.add("d-none");
    return suggestSavedFromBank();
}

function renderSavingsGoals(goals) {
    savingsGoals = goals;
    const target = document.getElementById("savingsGoalList");
    if (!goals.length) {
        target.innerHTML = `<div class="empty-state">No savings goals yet.</div>`;
        return;
    }
    target.innerHTML = goals.map(goal => {
        const p = goal.progress || {};
        const money = value => Alfred.formatCurrency(value, goal.currency || "INR");
        const plan = p.status === "reached" ? "Target reached."
            : p.status === "overdue" ? `Target date passed with ${money(p.remaining)} left.`
            : p.monthly_needed != null ? `${money(p.monthly_needed)} a month for ${p.months_left} month(s) reaches it.`
            : `${money(p.remaining)} left. Add a target date to see a monthly amount.`;
        return `
        <div class="mini-card surface-card" data-goal-id="${goal.id}">
            <div class="d-flex justify-content-between flex-wrap gap-2">
                <strong>${Alfred.escapeHtml(goal.name)}</strong>
                <span class="muted small">${money(goal.saved_amount)} of ${money(goal.target_amount)}${goal.target_date ? ` by ${Alfred.formatDate(goal.target_date)}` : ""}</span>
            </div>
            <div class="progress my-2" role="progressbar" aria-label="${Alfred.escapeHtml(goal.name)} progress" aria-valuenow="${p.percent}" aria-valuemin="0" aria-valuemax="100">
                <div class="progress-bar" style="width: ${Number(p.percent) || 0}%"></div>
            </div>
            <p class="small mb-2">${Alfred.escapeHtml(`${p.percent}% saved. ${plan}`)}</p>
            <div class="d-flex flex-wrap gap-2 align-items-end">
                <div>
                    <label class="form-label small mb-1" for="savingsGoalUpdate${goal.id}">Saved so far</label>
                    <input class="form-control form-control-sm" id="savingsGoalUpdate${goal.id}" type="number" min="0" step="0.01" value="${Alfred.escapeHtml(String(goal.saved_amount))}">
                </div>
                <button type="button" class="btn btn-outline-primary btn-sm" data-goal-save="${goal.id}" aria-label="Update saved amount for ${Alfred.escapeHtml(goal.name)}">Update</button>
                <button type="button" class="btn btn-outline-secondary btn-sm" data-goal-edit="${goal.id}" aria-label="Edit goal ${Alfred.escapeHtml(goal.name)}">Edit</button>
                <button type="button" class="btn btn-outline-danger btn-sm" data-goal-delete="${goal.id}" aria-label="Delete goal ${Alfred.escapeHtml(goal.name)}">Delete</button>
            </div>
            ${p.status === "open" && p.months_left ? `
            <div class="d-flex flex-wrap gap-2 align-items-end mt-2">
                <div>
                    <label class="form-label small mb-1" for="savingsGoalPlanAmount${goal.id}">If I save each month</label>
                    <input class="form-control form-control-sm" id="savingsGoalPlanAmount${goal.id}" type="number" min="0" step="0.01">
                </div>
                <button type="button" class="btn btn-outline-secondary btn-sm" data-goal-plan="${goal.id}" aria-label="Return needed for ${Alfred.escapeHtml(goal.name)}">Return needed</button>
                <button type="button" class="btn btn-outline-secondary btn-sm" data-goal-invest="${goal.id}" aria-label="My investments by the date of ${Alfred.escapeHtml(goal.name)}">My investments by then</button>
            </div>
            <p class="small mt-2 mb-0" id="savingsGoalPlanResult${goal.id}" aria-live="polite"></p>
            <p class="small mt-2 mb-0" id="savingsGoalInvestResult${goal.id}" aria-live="polite"></p>` : ""}
        </div>`;
    }).join("");
    target.querySelectorAll("[data-goal-save]").forEach(button => button.addEventListener("click", () => updateSavingsGoal(button)));
    target.querySelectorAll("[data-goal-delete]").forEach(button => button.addEventListener("click", () => deleteSavingsGoal(button)));
    target.querySelectorAll("[data-goal-edit]").forEach(button => button.addEventListener("click", () => editSavingsGoal(button.dataset.goalEdit)));
    target.querySelectorAll("[data-goal-plan]").forEach(button => button.addEventListener("click", () => planSavingsGoal(button)));
    target.querySelectorAll("[data-goal-invest]").forEach(button => button.addEventListener("click", () => projectGoalInvestments(button)));
}

// INV-06: the owner's holdings in the goal's currency, grown to the goal's date at the returns they entered.
function projectGoalInvestments(button) {
    const id = button.dataset.goalInvest;
    const result = document.getElementById(`savingsGoalInvestResult${id}`);
    button.disabled = true;
    Alfred.fetchJSON(`/api/budgets/goals/${id}/investments/`)
        .then(data => {
            const money = value => Alfred.formatCurrency(value, data.currency);
            const parts = data.holdings.slice(0, 5).map(item => `${item.name} ${money(item.projected)}`);
            const more = data.holdings.length > 5 ? `, and ${data.holdings.length - 5} more` : "";
            const lead = data.holdings.length
                ? `In ${data.months_left} month(s) your ${data.currency} investments could be about ${money(data.projected_total)} (${parts.join(", ")}${more}), ${data.covers_percent}% of the ${money(data.target_amount)} target.`
                : `No investments in ${data.currency} to count.`;
            const other = data.other_currency_holdings ? ` ${data.other_currency_holdings} holding(s) in other currencies are left out; nothing is converted.` : "";
            result.textContent = `${lead}${other} ${data.assumptions.join(" ")}`;
        })
        .catch(error => { result.textContent = error.message; })
        .finally(() => { button.disabled = false; });
}

const GOAL_RETURN_BANDS = {
    no_growth: "No growth needed: saving this much reaches the target on its own.",
    conservative: "Conservative (up to 4% a year).",
    moderate: "Moderate (up to 8% a year).",
    aggressive: "Aggressive (up to 12% a year).",
    unrealistic: "Unrealistic: above 12% a year. Save more each month or move the date.",
};

function planSavingsGoal(button) {
    const id = button.dataset.goalPlan;
    const amount = document.getElementById(`savingsGoalPlanAmount${id}`).value;
    const result = document.getElementById(`savingsGoalPlanResult${id}`);
    button.disabled = true;
    Alfred.fetchJSON(`/api/budgets/goals/${id}/plan/?monthly_contribution=${encodeURIComponent(amount || "0")}`)
        .then(data => {
            const needed = data.required_annual_return_percent;
            const lead = needed == null ? "Even 100% a month would not reach this target." : `Needs about ${needed}% a year.`;
            result.textContent = `${lead} ${GOAL_RETURN_BANDS[data.band] || ""} ${data.assumptions.join(" ")}`;
        })
        .catch(error => { result.textContent = error.message; })
        .finally(() => { button.disabled = false; });
}

function submitSavingsGoal(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    if (button.disabled) return;
    const payload = Object.fromEntries(new FormData(form).entries());
    // Amounts may be typed with Indian or Western grouping (3,00,000); the API takes plain numbers.
    payload.target_amount = payload.target_amount.replaceAll(",", "");
    payload.saved_amount = payload.saved_amount.replaceAll(",", "") || "0";
    const editing = form.dataset.editing;
    if (!payload.target_date) { if (editing) payload.target_date = null; else delete payload.target_date; }
    button.disabled = true;
    Alfred.fetchJSON(editing ? `/api/budgets/goals/${editing}/` : "/api/budgets/goals/", { method: editing ? "PATCH" : "POST", body: JSON.stringify(payload) })
        .then(() => { showSavingsGoalFeedback(editing ? "Goal updated." : "Goal saved.", "success"); stopEditingSavingsGoal(); return loadSavingsGoals(); })
        .catch(error => showSavingsGoalFeedback(error.message, "danger"))
        .finally(() => { button.disabled = false; });
}

function updateSavingsGoal(button) {
    const id = button.dataset.goalSave;
    const value = document.getElementById(`savingsGoalUpdate${id}`).value;
    button.disabled = true;
    Alfred.fetchJSON(`/api/budgets/goals/${id}/`, { method: "PATCH", body: JSON.stringify({ saved_amount: value || "0" }) })
        .then(() => { showSavingsGoalFeedback("Progress updated.", "success"); return loadSavingsGoals(); })
        .catch(error => { button.disabled = false; showSavingsGoalFeedback(error.message, "danger"); });
}

function deleteSavingsGoal(button) {
    if (!window.confirm("Delete this savings goal? Your transactions and budgets are not affected.")) return;
    button.disabled = true;
    Alfred.fetchJSON(`/api/budgets/goals/${button.dataset.goalDelete}/`, { method: "DELETE" })
        .then(() => { showSavingsGoalFeedback("Goal deleted.", "success"); return loadSavingsGoals(); })
        .catch(error => { button.disabled = false; showSavingsGoalFeedback(error.message, "danger"); });
}

function showSavingsGoalFeedback(message, tone) {
    const box = document.getElementById("savingsGoalFeedback");
    box.className = `alert alert-${tone}`;
    box.textContent = message;
}

function showBudgetFeedback(message, tone) {
    const box = document.getElementById("budgetPlanFeedback");
    box.className = `alert alert-${tone} mb-0`;
    box.textContent = message;
    box.classList.remove("d-none");
}

function setBudgetMonthDefault() {
    const field = document.getElementById("budgetMonth");
    if (!field.value) {
        field.value = new Date().toLocaleDateString("en-IN", { month: "short", year: "numeric" });
    }
}

function categoryTone(status) {
    if (status === "over") {
        return "status-high";
    }
    if (status === "warning") {
        return "status-guarded";
    }
    return "status-stable";
}

// FIN2-001: the complete profile, read only; declared items are written only when the owner submits one.
const DEBT_KINDS = ["bnpl", "other_debt"];

function showDeclaredPayment() {
    const debt = DEBT_KINDS.includes(document.getElementById("declaredKind")?.value);
    const box = document.getElementById("declaredPaymentBox");
    if (!box) return;
    box.hidden = !debt;
    box.querySelector("input").disabled = !debt;
}

function loadFinancialProfile() {
    const target = document.getElementById("financialProfileResult");
    if (!target) return Promise.resolve();
    return Promise.all([Alfred.fetchJSON("/api/budgets/profile/"), Alfred.fetchJSON("/api/budgets/declared/")]).then(([data, declared]) => {
        const e = Alfred.escapeHtml, money = value => value == null ? "Not known" : Alfred.formatCurrency(value, "INR");
        const label = basis => ({ actual: "actual", estimated: "estimated", projected: "projected", unknown: "not known" }[basis] || e(basis));
        const row = (title, amount, basis) => `<tr><th scope="row">${title}</th><td class="text-end">${money(amount)}</td><td>${label(basis)}</td></tr>`;
        const table = (id, caption, rows) => `<div class="table-responsive" tabindex="0"><table class="table table-sm" id="${id}"><caption>${caption}</caption>
            <thead><tr><th scope="col">Item</th><th scope="col" class="text-end">Amount</th><th scope="col">Basis</th></tr></thead><tbody>${rows}</tbody></table></div>`;
        const income = data.income.items.map(item => row(e(item.kind === "salary" ? item.title : `${item.title}: ${item.name}`), item.amount, item.basis)).join("")
            + row("<strong>Total each month</strong>", data.income.total_monthly, data.income.basis)
            + row("Total over a year", data.income.annual_projected, data.income.annual_projected == null ? "unknown" : "projected");
        const spending = data.expenses.groups.map(group => row(e(group.title), group.monthly, group.basis)).join("")
            + row("<strong>Total each month</strong>", data.expenses.total_monthly, data.expenses.total_monthly == null ? "unknown" : "actual");
        const owned = [...data.assets.recorded.map(item => row(e(item.title), item.amount, item.basis)),
            ...data.assets.declared.map(item => row(`${e(item.title)}: ${e(item.name)} (declared)`, item.amount, item.basis))].join("");
        const owed = [...data.liabilities.recorded.map(item => row(e(item.title), item.amount, item.basis)),
            ...data.liabilities.declared.map(item => row(`${e(item.title)}: ${e(item.name)} (declared)`, item.amount, item.basis))].join("");
        const r = data.ratios;
        const runway = r.runway_months.value === "not_running_down" ? "Not running down: income covers spending"
            : r.runway_months.value == null ? "Not known" : `${e(r.runway_months.value)} months`;
        Alfred.setHTML(target, `
            <dl class="row mb-3" id="financialProfileRatios">
                <dt class="col-sm-5">Loan payments as % of income (${label(r.debt_to_income.basis)})</dt><dd class="col-sm-7">${r.debt_to_income.value == null ? "Not known" : `${e(r.debt_to_income.value)}%`}</dd>
                <dt class="col-sm-5">Emergency fund (${label(r.emergency_months.basis)})</dt><dd class="col-sm-7">${r.emergency_months.value == null ? "Not known" : `${e(r.emergency_months.value)} months of essential spending`}</dd>
                <dt class="col-sm-5">Cash runway (${label(r.runway_months.basis)})</dt><dd class="col-sm-7">${runway}</dd>
                <dt class="col-sm-5">Net worth from your records (actual)</dt><dd class="col-sm-7">${money(data.net_worth.recorded)}</dd>
                <dt class="col-sm-5">Net worth with what you declared (${label(data.net_worth.basis_with_declared)})</dt><dd class="col-sm-7">${money(data.net_worth.with_declared)}</dd>
            </dl>
            ${data.warnings.map(text => `<div class="alert alert-warning" role="note">${e(text)}</div>`).join("")}
            <div class="row g-3">
                <div class="col-lg-6">${table("financialProfileIncome", "Income", income)}</div>
                <div class="col-lg-6">${table("financialProfileSpending", `Spending, average of ${data.expenses.months_sampled} recent month(s)`, spending)}</div>
                <div class="col-lg-6">${table("financialProfileAssets", "What you own", owned || row("Nothing recorded", null, "unknown"))}</div>
                <div class="col-lg-6">${table("financialProfileDebts", "What you owe", owed || row("Nothing recorded", null, "unknown"))}</div>
            </div>
            <ul class="small mb-0" id="financialProfileRules">
                <li>${e(data.assets.note)}</li>${data.rules.map(text => `<li>${e(text)}</li>`).join("")}
                ${data.left_out.map(item => `<li>Not added (${e(item.currency)}): ${e(item.kind)}, ${e(item.name)}.</li>`).join("")}
            </ul>`);
        const list = document.getElementById("declaredItemList");
        list.innerHTML = declared.length ? declared.map(item => `<div class="mini-card d-flex justify-content-between align-items-center gap-2">
            <span>${e(item.name)}: ${Alfred.formatCurrency(item.amount, item.currency || "INR")} (${e(item.basis)})</span>
            <button class="btn btn-sm btn-outline-danger" type="button" data-declared-delete="${item.id}" aria-label="Remove ${e(item.name)}">Remove</button></div>`).join("")
            : `<div class="empty-state">Nothing declared yet.</div>`;
        list.querySelectorAll("[data-declared-delete]").forEach(button => button.addEventListener("click", () => deleteDeclaredItem(button)));
    }).catch(error => Alfred.setHTML(target, `<div class="alert alert-danger mb-0" role="alert">${Alfred.escapeHtml(error.message)}</div>`));
}

function showDeclaredFeedback(message, tone) {
    const box = document.getElementById("declaredItemFeedback");
    box.className = `alert alert-${tone}`;
    box.textContent = message;
}

function submitDeclaredItem(event) {
    event.preventDefault();
    const form = event.currentTarget, button = form.querySelector('button[type="submit"]');
    const payload = Object.fromEntries(new FormData(form).entries());
    button.disabled = true;
    Alfred.fetchJSON("/api/budgets/declared/", { method: "POST", body: JSON.stringify({ ...payload, currency: "INR" }) })
        .then(() => { showDeclaredFeedback("Added.", "success"); form.reset(); showDeclaredPayment(); return loadFinancialProfile(); })
        .catch(error => showDeclaredFeedback(error.message, "danger"))
        .finally(() => { button.disabled = false; });
}

function deleteDeclaredItem(button) {
    if (!window.confirm("Remove this declared item? Your records are not affected.")) return;
    button.disabled = true;
    Alfred.fetchJSON(`/api/budgets/declared/${button.dataset.declaredDelete}/`, { method: "DELETE" })
        .then(() => { showDeclaredFeedback("Removed.", "success"); return loadFinancialProfile(); })
        .catch(error => { button.disabled = false; showDeclaredFeedback(error.message, "danger"); });
}
