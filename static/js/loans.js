let loanTrendChart;
let loanIndex = new Map();
let selectedLoanIds = new Set();
let foreclosureLoanId = null;
let movingLoanId = null;

document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("loanPlannerRoot")) {
        return;
    }

    document.querySelector('#loanForm select[name="loan_type"]').addEventListener("change", toggleHomeLoanFields);
    document.querySelector('#loanForm input[name="principal"]').addEventListener("input", updateHomeLoanDerivedFields);
    document.querySelector('#loanForm input[name="home_purchase_price"]').addEventListener("input", updateHomeLoanDerivedFields);
    document.querySelector('#loanForm input[name="home_other_upfront_payments"]').addEventListener("input", updateHomeLoanDerivedFields);
    document.querySelector('#loanForm input[name="home_down_payment"]').addEventListener("input", updateHomeLoanDerivedFields);
    document.getElementById("loanForm").addEventListener("submit", submitLoanForm);
    document.getElementById("loanConsolidationForm").addEventListener("submit", submitLoanConsolidation);
    document.getElementById("loanForeclosureForm").addEventListener("submit", submitLoanForeclosure);
    document.getElementById("loanMoveForm").addEventListener("submit", submitLoanMove);
    document.getElementById("loanMoveForm").addEventListener("input", renderLoanMoveTopUp);
    document.getElementById("loanMoveCancel").addEventListener("click", closeLoanMove);
    document.getElementById("loanCancelButton").addEventListener("click", resetLoanForm);
    document.getElementById("loanImportBtn").addEventListener("click", importLoanPdf);
    document.getElementById("loanStrategyForm")?.addEventListener("submit", submitLoanStrategies);
    document.getElementById("loanForeclosurePlanForm")?.addEventListener("submit", submitForeclosurePlan);
    document.getElementById("loanScenarioForm")?.addEventListener("submit", submitLoanScenario);
    document.getElementById("creditCardStatementForm")?.addEventListener("submit", submitCardStatement);
    document.getElementById("creditCardTransferForm")?.addEventListener("submit", submitCardTransfer);
    loadCreditCards();
    document.getElementById("loanScenarioKind")?.addEventListener("change", showScenarioFields);
    showScenarioFields();
    document.getElementById("loanDetectBtn").addEventListener("click", detectLoansFromExpenses);
    document.getElementById("loanPrepaymentForm").addEventListener("submit", submitLoanPrepayment);
    resetLoanForm();
    resetLoanConsolidationForm();
    resetForeclosureForm();
    loadLoanPage();
    Alfred.enableLiveRefresh("loans-live", loadLoanPage, { rootId: "loanPlannerRoot" });
});

function loadLoanPage({ live = false } = {}) {
    if (!live) Alfred.setPageBusy("loanPlannerRoot", true, { label: "Loading your loans" });
    return Alfred.fetchJSON("/api/loans/summary/")
        .then(payload => {
            // Interaction can begin after the background request was sent.
            if (live && Alfred.shouldPauseLiveRefresh(document.getElementById("loanPlannerRoot"))) return false;
            renderLoanSummary(payload);
            Alfred.clearPageAlert("loanPlannerRoot");
        })
        .catch(error => {
            Alfred.upsertPageAlert("loanPlannerRoot", error.message, "danger");
        })
        .finally(() => { if (!live) Alfred.setPageBusy("loanPlannerRoot", false); });
}

function renderLoanSummary(payload) {
    const summary = payload.summary;
    const behavior = payload.behavior;
    const pendingForeclosureBalance = Number(summary.pending_foreclosure_balance || summary.pending_foreclosure_excluded_balance || 0);
    const homeSummary = summary.home_ownership_summary || {};

    document.getElementById("loanDebtRatio").textContent = behavior.loan_dti == null ? "Not known" : Alfred.formatPercent(behavior.loan_dti);

    const owed = summary.manual_loans.filter(item => item.counts_toward_liabilities);
    const paying = summary.manual_loans.filter(item => item.counts_toward_recurring_emi);
    const leftOut = Number(summary.unconfirmed_loan_count || 0) ? [`${Number(summary.unconfirmed_loan_count)} estimated loan(s) awaiting your review are left out.`] : [];
    const cards = [
        {
            kicker: "Active loans",
            value: summary.active_loans,
            caption: "Loans you are still paying.",
        },
        {
            kicker: "Left to pay",
            value: Alfred.formatCurrency(summary.manual_total_outstanding),
            caption: pendingForeclosureBalance
                ? `${Alfred.formatCurrency(pendingForeclosureBalance)} is pending foreclosure verification and still counted in liabilities.`
                : "Saved balances, or repayment estimates where no balance is entered.",
            calc: [...owed.map(item => `${Alfred.escapeHtml(item.lender || "Loan")}: ${Alfred.formatCurrency(item.estimated_balance)}`), `Total: ${Alfred.formatCurrency(summary.manual_total_outstanding)}`, ...leftOut],
        },
        {
            kicker: "EMIs a month",
            value: Alfred.formatCurrency(summary.manual_total_emi),
            caption: "All your loan EMIs together.",
            calc: [...paying.map(item => `${Alfred.escapeHtml(item.lender || "Loan")}: ${Alfred.formatCurrency(item.emi)} a month`), `Total: ${Alfred.formatCurrency(summary.manual_total_emi)} a month`, ...leftOut],
        },
        {
            kicker: "Repayments found in statements",
            value: Alfred.formatCurrency(summary.detected_repayment_total),
            caption: summary.projected_payoff_months == null ? "At least one loan's EMI never repays it at its recorded rate." : `${summary.projected_payoff_months} months until every loan is paid, at today's EMIs.`,
        },
    ];
    if (summary.foreclosure_pending_count || summary.reconciled_foreclosures) cards.push({
        kicker: "Loans being closed early",
        value: summary.foreclosure_pending_count,
        caption: `${summary.reconciled_foreclosures} closing payment${summary.reconciled_foreclosures === 1 ? "" : "s"} found in your statements.`,
    });
    (summary.other_currencies || []).forEach(group => cards.push({
        kicker: `Loans in ${Alfred.escapeHtml(group.currency)}`,
        value: group.approximate && Alfred.showHomeCurrency() ? `${Alfred.formatApproximate(group.approximate, "outstanding")} <small class="text-muted">(${Alfred.formatCurrency(group.outstanding, group.currency)})</small>` : Alfred.formatCurrency(group.outstanding, group.currency),
        caption: `${group.loans} loan(s), EMI ${Alfred.formatCurrency(group.monthly_emi, group.currency)} a month. Kept out of rupee totals.${group.approximate ? ` ${Alfred.formatApproximate(group.approximate, "outstanding")} in your currency.` : ""} ${Alfred.approximateNote(summary.display_currency)}`,
    }));
    const display = summary.display_currency || {};
    if (display.totals?.outstanding != null) {
        cards.push({ kicker: `All loans in ${Alfred.escapeHtml(display.currency)}`, value: Alfred.formatApproximate({ currency: display.currency, outstanding: display.totals.outstanding }, "outstanding"),
            caption: Alfred.approximateNote(display) });
    }
    if (Number(homeSummary.positions || 0) > 0) {
        const purchasePrice = Number(homeSummary.purchase_price_total || 0);
        cards.push({
            kicker: "Home you own so far",
            value: Alfred.formatCurrency(homeSummary.equity_built_total || 0),
            caption: `Out of ${Alfred.formatCurrency(homeSummary.property_acquisition_cost_total || purchasePrice)} the home cost you.`,
        });
    }

    Alfred.setHTML(document.getElementById("loanSummaryCards"), cards.map(card => `
        <article class="metric-card">
            <p class="metric-kicker">${card.kicker}</p>
            <h2 class="metric-value">${card.value}</h2>
            <p class="metric-caption">${card.caption}</p>
            ${Alfred.calcDetails(card.calc)}
        </article>
    `).join(""));

    renderPendingForeclosureNotice(summary, payload.balance_sheet || {});
    const verificationNotice = document.getElementById("loanVerificationNotice");
    const unconfirmed = Number(summary.unconfirmed_loan_count || 0);
    verificationNotice.className = unconfirmed ? "alert alert-warning mb-4" : "d-none mb-4";
    verificationNotice.textContent = unconfirmed
        ? `${unconfirmed} estimated loan(s) need review. Their balances, EMI commitments and home values are excluded from financial totals, and you get no EMI reminders for them. Edit a loan to check and confirm its terms.`
        : "";
    renderLoanChart(payload.chart);
    renderLoanTable(summary.manual_loans.concat(summary.other_currency_loans || []));
    renderRecentClosures(payload.recent_closures || []);
    renderDetectedRepayments(summary.detected_repayments);
    renderLoanImportHistory(payload.recent_imports || []);
}

function renderPendingForeclosureNotice(summary, balanceSheet) {
    const target = document.getElementById("loanPendingForeclosureNotice");
    if (!target) {
        return;
    }
    const pendingBalance = Number(summary.pending_foreclosure_balance || summary.pending_foreclosure_excluded_balance || 0);
    const totalLiabilities = Number(balanceSheet.total_liabilities || 0);
    if (pendingBalance <= 0 || Number(summary.foreclosure_pending_count || 0) <= 0) {
        target.className = "d-none mb-4";
        Alfred.setHTML(target, "");
        return;
    }

    target.className = "alert alert-warning border-0 shadow-sm mb-4";
    Alfred.setHTML(target, `
        <div class="fw-semibold">Pending foreclosure still counts as debt.</div>
        <div class="small mt-1">
            ${Alfred.formatCurrency(pendingBalance)} remains inside liabilities and net worth until Alfred confirms a full closure-payment match from statements.
            Current tracked liabilities: ${Alfred.formatCurrency(totalLiabilities)}.
        </div>
    `);
}

function renderLoanChart(chart) {
    const ctx = document.getElementById("loanTrendChart");
    loanTrendChart = Alfred.renderChart(loanTrendChart, ctx, {
        type: "line",
        data: {
            labels: chart.labels,
            datasets: [{
                label: "Detected loan repayments",
                data: chart.values,
                fill: true,
                tension: 0.28,
            }],
        },
        options: {
            plugins: {
                legend: { display: false },  // one line: the card title names it
            },
            scales: {
                y: { beginAtZero: true },
            },
        },
    });
}

function homeButtons(item) {
    const button = (action, words) => `<button class="btn btn-sm btn-outline-primary mt-2 me-1" type="button" data-do="${action}" data-id="${item.id}" aria-label="${words}: ${Alfred.escapeHtml(item.lender || "home loan")}">${words}</button>`;
    const question = item.home_question;
    if (!question) return button("setHomeSold", homeIsOut(item) ? "I still own this home" : "I sold this home");
    return `<p class="small mt-2 mb-0" data-home-question>${Alfred.escapeHtml(question.text)}</p>
        ${question.same ? button("setHomeSame", "It is the same home") : ""}${button("setHomeOwned", question.same ? "It is another home I own" : "I still own this home")}${button("setHomeSold", "I sold this home")}`;
}

const homeIsOut = loan => loan.closure_reason === "home_sold" || loan.home_check === "same";

function renderLoanTable(loans) {
    loanIndex = new Map();
    renderPrepaymentLoans(loans);
    const target = document.getElementById("loanTableBody");
    const activeIds = new Set(loans.filter(item => item.is_active && item.verification_status === "confirmed").map(item => item.id));
    selectedLoanIds.forEach(id => {
        if (!activeIds.has(id)) {
            selectedLoanIds.delete(id);
        }
    });
    if (foreclosureLoanId && !activeIds.has(foreclosureLoanId) && !loans.some(item => item.id === foreclosureLoanId && item.status === "foreclosure_pending")) {
        resetForeclosureForm();
    }

    if (!loans.length) {
        selectedLoanIds.clear();
        resetForeclosureForm();
        Alfred.setHTML(target, `<tr><td colspan="7" class="text-center muted py-4">No loans yet. Add one under Add a loan, or upload a statement and ALFRED will look for EMIs.</td></tr>`);
        renderConsolidationSelection();
        return;
    }

    Alfred.setHTML(target, loans.map(item => {
        loanIndex.set(item.id, item);
        const money = value => Alfred.formatCurrency(value, item.currency);
        const currencyCopy = item.currency && item.currency !== "INR"
            ? `<div class="small text-warning-emphasis" data-loan-currency>Recorded in ${Alfred.escapeHtml(item.currency)} | Kept out of rupee totals</div>`
            : "";
        const confirmed = item.verification_status === "confirmed";
        const loanLabel = Alfred.escapeHtml(item.loan_type_label || formatLoanType(item.loan_type));
        const accountRef = item.loan_account_number
            ? `<div class="muted small">A/C ${Alfred.escapeHtml(item.loan_account_number)}</div>`
            : "";
        const statusCopy = item.closure_reason
            ? `<div class="muted small text-capitalize">${Alfred.escapeHtml(item.status || "closed")} | ${Alfred.escapeHtml(item.closure_reason.replace("_", " "))}</div>`
            : "";
        const nearlyPaidCopy = item.nearly_paid
            ? `<div class="small text-warning-emphasis" data-loan-nearly-paid>Nearly paid: ${money(item.remaining_balance)} left. ALFRED does not close loans on its own; close it with the lender's closure letter when it is done.</div>`
            : "";
        const consolidationCopy = item.consolidated_into_id
            ? `<div class="muted small">${item.status === "foreclosed" ? "Moved" : "Joined"} into loan #${item.consolidated_into_id}</div>`
            : item.transferred_balance != null
                ? `<div class="muted small" data-loan-moved>${money(item.transferred_balance)} closed your old loan · top-up ${money(item.top_up_amount)}</div>`
                : "";
        const homeCashCopy = item.loan_type === "home" && (
            Number(item.home_purchase_price || 0) > 0
            || Number(item.home_down_payment || 0) > 0
            || Number(item.home_other_upfront_payments || 0) > 0
        )
            ? `<div class="muted small">${Number(item.home_purchase_price || 0) > 0 ? `Price ${money(item.home_purchase_price || 0)} · ` : ""}paid at the start ${item.transferred_balance != null && !Number(item.home_down_payment) ? "not recorded" : money(Number(item.home_down_payment || 0) + Number(item.home_other_upfront_payments || 0))}</div>`
            : "";
        const terms = [item.apr != null ? `APR ${Alfred.escapeHtml(String(item.apr))}%` : "", item.rate_type ? Alfred.escapeHtml(item.rate_type) : "",
            item.processing_fee != null ? `Processing fee ${money(item.processing_fee)}` : "", item.insurance_charges != null ? `Insurance ${money(item.insurance_charges)}` : "",
            item.lock_in_months != null ? `Lock-in ${item.lock_in_months} months` : "", item.prepayment_restrictions ? `Prepayment: ${Alfred.escapeHtml(item.prepayment_restrictions)}` : ""].filter(Boolean);
        const termsCopy = `<div class="muted small" data-loan-terms>${terms.length ? `${terms.join(" · ")}${item.terms_source === "document" ? " (from its papers)" : " (entered by you)"}` : "Contract terms not recorded"}</div>`;
        return `
            <tr>
                <td>
                    ${item.is_active && confirmed ? `<input type="checkbox" class="form-check-input" aria-label="Pick ${loanLabel} to join with another loan" ${selectedLoanIds.has(item.id) ? "checked" : ""} data-do="toggleLoanSelection" data-id="${item.id}">` : `<span class="muted small">-</span>`}
                </td>
                <td>
                    <div class="fw-semibold">${loanLabel}</div>
                    <div class="small ${confirmed ? "muted" : "text-warning-emphasis"}">${Alfred.escapeHtml(item.verification_label)}${confirmed ? "" : " · not in your totals yet"}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.lender || "Lender not recorded")}</div>
                    ${accountRef}
                    ${currencyCopy}
                    ${homeCashCopy}
                    ${termsCopy}
                    ${statusCopy}
                    ${nearlyPaidCopy}
                    ${consolidationCopy}
                    ${item.is_active ? `<button class="btn btn-sm btn-outline-primary mt-2" type="button" data-do="openLoanMove" data-id="${item.id}" aria-label="${Alfred.escapeHtml(item.lender || "Loan")} ${Alfred.escapeHtml(item.loan_type || "")}: moved to another bank">Moved to another bank</button>` : ""}
                    ${item.home_question || item.loan_type === "home" && confirmed && !item.is_active && loans.find(other => other.id === item.consolidated_into_id)?.loan_type !== "home" ? homeButtons(item) : ""}
                </td>
                <td class="text-end">${money(item.emi)}</td>
                <td class="text-end">${money(item.estimated_balance)}${item.balance_label ? `<div class="muted small" data-balance-basis="estimated">${Alfred.escapeHtml(item.balance_label)}</div>` : ""}</td>
                <td class="text-end">${confirmed ? item.months_remaining ?? `<span class="text-warning-emphasis" title="The EMI does not cover the interest">Never at this EMI</span>` : `<span class="muted" title="Worked out from guessed terms">-</span>`}</td>
                <td class="small loan-extra-cell">
                    ${confirmed ? `<div>${money(item.recommended_prepayment)}</div>
                    <div class="muted">Ends around: ${item.projected_end_date ? Alfred.formatDate(item.projected_end_date) : "none; the EMI does not repay this loan"}</div>` : "Review loan terms first"}
                </td>
                <td class="loan-actions-cell">
                    <button class="btn btn-sm btn-outline-primary me-2" type="button" data-do="editLoan" data-id="${item.id}" aria-label="Edit ${Alfred.escapeHtml(item.lender || "loan")} ${Alfred.escapeHtml(item.loan_type || "")}">Edit</button>
                    ${(item.is_active || item.status === "foreclosure_pending") && confirmed ? `<button class="btn btn-sm btn-outline-secondary me-2" type="button" data-do="prepareForeclosure" data-id="${item.id}">${item.status === "foreclosure_pending" ? "Send a corrected letter" : "Close early"}</button>` : ""}
                    <button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteLoan" data-id="${item.id}" aria-label="Delete ${Alfred.escapeHtml(item.lender || "loan")} ${Alfred.escapeHtml(item.loan_type || "")}">Delete</button>
                </td>
            </tr>
        `;
    }).join(""));

    renderConsolidationSelection();
}

function renderDetectedRepayments(items) {
    const target = document.getElementById("loanDetectedRepayments");
    if (!items.length) {
        Alfred.setHTML(target, `<div class="detail-item">No loan repayments detected from imported statements yet.</div>`);
        return;
    }

    Alfred.setHTML(target, items.map(item => `
        <div class="detail-item mb-3">
            <div class="d-flex justify-content-between gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.merchant)}</div>
                    <div class="muted small">${Alfred.formatDate(item.date)} | ${Alfred.escapeHtml(item.category)}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.description)}</div>
                    ${item.linked_loan ? `<div class="muted small">Matched loan: ${Alfred.escapeHtml(item.linked_loan)}${item.match_status === "review" ? " | waiting for your review" : item.match_status ? ` | ${Alfred.escapeHtml(item.match_status)}` : ""}</div>` : ""}
                    ${item.match_status === "review" && item.payment_id ? `
                        <div class="d-flex flex-wrap gap-2 mt-2">
                            <button class="btn btn-sm btn-outline-primary" type="button" data-loan-payment-review="accept" data-payment-id="${Number(item.payment_id)}" aria-label="Accept: this ${Alfred.formatCurrency(item.amount)} payment on ${Alfred.formatDate(item.date)} is to ${Alfred.escapeHtml(item.linked_loan)}">Accept</button>
                            <button class="btn btn-sm btn-outline-secondary" type="button" data-loan-payment-review="reject" data-payment-id="${Number(item.payment_id)}" aria-label="Reject: this ${Alfred.formatCurrency(item.amount)} payment on ${Alfred.formatDate(item.date)} is not to ${Alfred.escapeHtml(item.linked_loan)}">Reject</button>
                        </div>` : ""}
                </div>
                <strong>${Alfred.formatCurrency(item.amount)}</strong>
            </div>
        </div>
    `).join(""));
    // One listener on the list: setHTML keeps unchanged rows, so a listener per button was added again on every reload
    // and one click sent the decision two or three times (in-app check 2026-12-12).
    if (target.dataset.reviewBound) return;
    target.dataset.reviewBound = "1";
    target.addEventListener("click", event => {
        const button = event.target.closest("[data-loan-payment-review]");
        if (!button || button.disabled) return;
        target.querySelectorAll("[data-loan-payment-review]").forEach(other => { other.disabled = true; });
        Alfred.fetchJSON(`/api/loans/payment-history/${button.dataset.paymentId}/review/`, {
            method: "POST",
            body: JSON.stringify({ decision: button.dataset.loanPaymentReview }),
        })
            .then(() => {
                showLoanMessage(button.dataset.loanPaymentReview === "accept"
                    ? "Payment accepted. A payment from before the balance you confirmed is kept as a record and does not lower that balance again."
                    : "Payment rejected. It no longer counts towards this loan.", "success");
                loadLoanPage();
            })
            .catch(error => {
                showLoanMessage(error.message, "danger");
                target.querySelectorAll("[data-loan-payment-review]").forEach(other => { other.disabled = false; });
            });
    });
}

function renderLoanImportHistory(items) {
    const target = document.getElementById("loanImportHistory");
    if (!target) {
        return;
    }
    if (!items.length) {
        Alfred.setHTML(target, `<div class="empty-state">No papers read yet.</div>`);
        return;
    }

    Alfred.setHTML(target, items.slice(0, 5).map(item => {
        const linkedLoans = Array.isArray(item.linked_loans) ? item.linked_loans : [];
        const linkedSummary = linkedLoans.length
            ? `${linkedLoans.length} loan record${linkedLoans.length === 1 ? "" : "s"} linked`
            : "Saved for review";
        return `
            <div class="mini-card">
                <div class="fw-semibold">${Alfred.escapeHtml(item.file_name || "Loan document")}</div>
                <div class="muted small">${Alfred.escapeHtml(formatLoanType(item.document_type || "other"))} | ${(Number(item.parse_confidence || 0) * 100).toFixed(0)}% | ${Alfred.formatDateTime(item.created_at)}</div>
                <div class="muted small mt-2">${Alfred.escapeHtml(item.parser_status_label || item.parser_status || "Unknown")} | ${Alfred.escapeHtml(linkedSummary)}</div>
                <div class="muted small mt-2">${Alfred.escapeHtml(item.summary || "")}</div>
                ${item.review_state ? `<a class="btn btn-sm btn-outline-primary mt-3" href="/loans/import-uploads/${Number(item.id)}/review/">${item.review_state === "confirmed" ? "View confirmed review" : "Review extracted loans"}</a>` : ""}
            </div>
        `;
    }).join(""));
}

function renderRecentClosures(items) {
    const target = document.getElementById("loanClosureActivity");
    if (!target) {
        return;
    }
    if (!items.length) {
        Alfred.setHTML(target, `<div class="detail-item">No foreclosure or no-due documents have been uploaded yet.</div>`);
        return;
    }

    Alfred.setHTML(target, items.slice(0, 6).map(item => {
        const snapshot = item.foreclosure_snapshot || {};
        const amount = snapshot.total_amount_payable ?? item.closure_amount;
        const matched = snapshot.matched_payment_total;
        const status = snapshot.reconciliation_status_label || snapshot.reconciliation_status || item.verification_status_label || item.verification_status || "Pending";
        const dateLabel = snapshot.effective_closure_date ? Alfred.formatDate(snapshot.effective_closure_date) : (item.closure_date ? Alfred.formatDate(item.closure_date) : "Date not detected");
        return `
            <div class="detail-item mb-3">
                <div class="d-flex justify-content-between gap-3 align-items-start">
                    <div>
                        <div class="fw-semibold">${Alfred.escapeHtml(item.file_name || "Closure document")}</div>
                        <div class="muted small">${Alfred.escapeHtml(item.parser_status_label || item.parser_status || "Unknown")} | ${Alfred.escapeHtml(item.verification_status_label || item.verification_status || "Pending")} | ${Alfred.escapeHtml(status)}</div>
                        <div class="muted small mt-1">${Alfred.escapeHtml(snapshot.document_type_label || snapshot.document_type || "Closure document")} | ${Alfred.escapeHtml(snapshot.lender_name || "")}</div>
                        <div class="muted small mt-1">${dateLabel}${snapshot.loan_account_number ? ` | A/C ${Alfred.escapeHtml(snapshot.loan_account_number)}` : ""}</div>
                        <div class="muted small mt-2">${Alfred.escapeHtml(snapshot.reconciliation_notes || item.verification_notes || "")}</div>
                    </div>
                    <div class="text-end">
                        <div><strong>${amount == null ? "Amount not known" : Alfred.formatCurrency(amount)}</strong></div>
                        ${matched == null ? "" : `<div class="muted small mt-1">Matched ${Alfred.formatCurrency(matched)}</div>`}
                    </div>
                </div>
            </div>
        `;
    }).join(""));
}

function submitLoanForm(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    const loanId = payload.id;
    delete payload.id;

    payload.principal = Number(payload.principal);
    payload.interest_rate = Number(payload.interest_rate);
    payload.emi = Number(payload.emi);
    payload.tenure_months = Number(payload.tenure_months);
    payload.remaining_balance = payload.remaining_balance ? Number(payload.remaining_balance) : null;
    payload.home_purchase_price = Number(payload.home_purchase_price || 0);
    payload.home_down_payment = Number(payload.home_down_payment || 0);
    payload.home_other_upfront_payments = Number(payload.home_other_upfront_payments || 0);
    payload.loan_account_number = payload.loan_account_number || "";
    ["apr", "processing_fee", "insurance_charges", "lock_in_months"].forEach(name => { payload[name] = payload[name] === "" ? null : Number(payload[name]); });
    payload.is_active = true;
    payload.confirm_estimate = form.elements.confirm_estimate.checked;

    const errorBox = document.getElementById("loanFormError");
    errorBox.classList.add("d-none");
    errorBox.textContent = "";

    Alfred.whileSending(form, Alfred.fetchJSON(loanId ? `/api/loans/${loanId}/` : "/api/loans/", {
        method: loanId ? "PATCH" : "POST",
        body: JSON.stringify(payload),
    }))
        .then(() => {
            resetLoanForm();
            showLoanMessage(loanId ? "Loan updated." : "Loan saved.", "success");
            loadLoanPage();
        })
        .catch(error => {
            errorBox.textContent = error.message;
            errorBox.classList.remove("d-none");
        });
}

function resetLoanForm() {
    const form = document.getElementById("loanForm");
    form.reset();
    form.elements.id.value = "";
    form.elements.loan_type.value = "home";
    form.elements.start_date.value = todayLocal();
    form.elements.tenure_months.value = 12;
    form.elements.home_purchase_price.value = 0;
    form.elements.home_down_payment.value = 0;
    form.elements.home_other_upfront_payments.value = 0;
    form.elements.confirm_estimate.checked = false;
    document.getElementById("loanVerificationFields").classList.add("d-none");
    document.getElementById("loanSubmitButton").textContent = "Save loan";
    document.getElementById("loanFormError").classList.add("d-none");
    toggleHomeLoanFields();
}

function resetLoanConsolidationForm() {
    const form = document.getElementById("loanConsolidationForm");
    form.reset();
    form.elements.loan_type.value = "personal";
    form.elements.start_date.value = todayLocal();
    form.elements.tenure_months.value = 12;
    document.getElementById("loanConsolidationFeedback").classList.add("d-none");
    renderConsolidationSelection();
}

function resetForeclosureForm() {
    foreclosureLoanId = null;
    const form = document.getElementById("loanForeclosureForm");
    form.reset();
    document.getElementById("foreclosureLoanId").value = "";
    document.getElementById("foreclosureLoanMeta").textContent = "Pick a loan under Loans, then press Close early.";
    document.getElementById("loanForeclosureFeedback").classList.add("d-none");
}

function editLoan(id) {
    const loan = loanIndex.get(id);
    if (!loan) {
        return;
    }

    const form = document.getElementById("loanForm");
    form.elements.id.value = loan.id;
    form.elements.loan_type.value = loan.loan_type;
    form.elements.lender.value = loan.lender || "";
    form.elements.loan_account_number.value = loan.loan_account_number || "";
    form.elements.principal.value = loan.principal;
    form.elements.interest_rate.value = loan.interest_rate;
    form.elements.emi.value = loan.emi;
    form.elements.tenure_months.value = loan.tenure_months;
    form.elements.remaining_balance.value = loan.remaining_balance ?? "";
    form.elements.home_purchase_price.value = loan.home_purchase_price || 0;
    form.elements.home_down_payment.value = loan.home_down_payment || 0;
    form.elements.home_other_upfront_payments.value = loan.home_other_upfront_payments || 0;
    form.elements.currency.value = loan.currency || "";
    form.elements.start_date.value = loan.start_date;
    form.elements.notes.value = loan.notes || "";
    ["apr", "processing_fee", "insurance_charges", "lock_in_months"].forEach(name => { form.elements[name].value = loan[name] ?? ""; });
    form.elements.rate_type.value = loan.rate_type || "";
    form.elements.prepayment_restrictions.value = loan.prepayment_restrictions || "";
    form.elements.confirm_estimate.checked = false;
    document.getElementById("loanVerificationFields").classList.toggle("d-none", loan.verification_status === "confirmed");
    document.getElementById("loanSubmitButton").textContent = "Update Loan";
    toggleHomeLoanFields();
    showLoanField(form.elements.loan_type);
}

// Focus opens the tab the form sits in; scrolling the window did not.
function showLoanField(field) {
    field.focus({ preventScroll: true });
    field.scrollIntoView({ block: "center" });
}

function showLoanMessage(message, tone) {
    Alfred.upsertPageAlert("loanPlannerRoot", message, tone, true);
}

function deleteLoan(id) {
    if (!window.confirm("Delete this loan from the manual register?")) {
        return;
    }

    Alfred.fetchJSON(`/api/loans/${id}/`, { method: "DELETE" })
        .then(() => {
            if (Number(document.getElementById("loanForm").elements.id.value) === id) resetLoanForm();
            showLoanMessage("Loan deleted.", "success");
            loadLoanPage();
        })
        .catch(showLoanError);
}

function setHomeSold(id) {
    if (homeIsOut(loanIndex.get(id))) return setHomeOwned(id);
    saveHome(id, { closure_reason: "home_sold" });
}

function setHomeOwned(id) {
    const loan = loanIndex.get(id);
    // A home stays in net worth after its loan is paid; only the owner knows it was sold.
    const paid = loan.consolidated_into_id ? (loan.status === "foreclosed" ? "balance_transfer" : "consolidated") : loan.status;
    saveHome(id, { closure_reason: loan.closure_reason === "home_sold" ? paid : loan.closure_reason, home_check: "own" });
}

function saveHome(id, answer) {
    Alfred.fetchJSON(`/api/loans/${id}/`, { method: "PATCH", body: JSON.stringify(answer) })
        .then(() => loadLoanPage()).catch(showLoanError);
}

function toggleLoanSelection(id, checked) {
    if (checked) {
        selectedLoanIds.add(id);
    } else {
        selectedLoanIds.delete(id);
    }
    renderConsolidationSelection();
}

function renderConsolidationSelection() {
    const target = document.getElementById("loanConsolidationSelection");
    const selected = [...selectedLoanIds].map(id => loanIndex.get(id)).filter(Boolean);
    // Added in paise, so many balances cannot drift by a paisa.
    const paise = selected.reduce((sum, item) => sum + BigInt(Math.round(Number(item.estimated_balance || 0) * 100)), 0n);
    const totalBalance = selected.length ? `${paise / 100n}.${String(paise % 100n).padStart(2, "0")}` : "";
    const principal = document.getElementById("consolidationPrincipal");
    if (!principal.value || principal.value === principal.dataset.filled) principal.value = totalBalance;  // an amount the person typed stays
    principal.dataset.filled = totalBalance;
    if (!selected.length) {
        Alfred.setHTML(target, "Tick two or more under Loans first.");
        return;
    }

    Alfred.setHTML(target, `
        <div><strong>${selected.length}</strong> loan(s) selected</div>
        <div class="muted small mt-1">${selected.map(item => Alfred.escapeHtml(item.lender || item.loan_type_label)).join(", ")}</div>
        <div class="muted small mt-1">Estimated carry balance ${Alfred.formatCurrency(totalBalance)}</div>
    `);
}

function submitLoanConsolidation(event) {
    event.preventDefault();
    if (selectedLoanIds.size < 2) {
        showLoanConsolidationFeedback("Select at least two active loans before consolidating.", "danger");
        return;
    }

    const payload = Object.fromEntries(new FormData(event.currentTarget).entries());
    payload.loan_ids = [...selectedLoanIds];
    payload.principal = Number(payload.principal || 0);
    payload.interest_rate = Number(payload.interest_rate || 0);
    payload.emi = Number(payload.emi || 0);
    payload.tenure_months = Number(payload.tenure_months || 0);

    Alfred.whileSending(event.currentTarget, Alfred.fetchJSON("/api/loans/consolidate/", {
        method: "POST",
        body: JSON.stringify(payload),
    }))
        .then(data => {
            selectedLoanIds.clear();
            resetLoanConsolidationForm();
            showLoanConsolidationFeedback(data.message || "Loans consolidated.", "success");
            loadLoanPage();
        })
        .catch(error => showLoanConsolidationFeedback(error.message, "danger"));
}

function showLoanConsolidationFeedback(message, tone) {
    const box = document.getElementById("loanConsolidationFeedback");
    box.className = `alert alert-${tone} mb-0`;
    box.textContent = message;
    box.classList.remove("d-none");
}

function prepareForeclosure(id) {
    const loan = loanIndex.get(id);
    if (!loan) {
        return;
    }
    foreclosureLoanId = id;
    document.getElementById("foreclosureLoanId").value = id;
    document.getElementById("foreclosureAmount").value = loan.estimated_balance || loan.remaining_balance || "";
    Alfred.setHTML(document.getElementById("foreclosureLoanMeta"), `
        <strong>${Alfred.escapeHtml(loan.lender || loan.loan_type_label)}</strong>
        <div class="muted small mt-1">Loan #${loan.id} | ${loan.balance_label ? `Balance ${Alfred.formatCurrency(loan.estimated_balance || 0)} (${Alfred.escapeHtml(loan.balance_label)})` : `Recorded balance ${Alfred.formatCurrency(loan.estimated_balance || 0)}`}</div>
    `);
    showLoanField(document.getElementById("foreclosureFile"));
}

function submitLoanForeclosure(event) {
    event.preventDefault();
    if (!foreclosureLoanId) {
        showLoanForeclosureFeedback("Select an active loan first.", "danger");
        return;
    }

    const payload = new FormData(event.currentTarget);
    Alfred.whileSending(event.currentTarget, Alfred.fetchJSON(`/api/loans/${foreclosureLoanId}/payoff/`, {
        method: "POST",
        body: payload,
    }))
        .then(data => {
            resetForeclosureForm();
            showLoanMessage(data.message || "Loan closed.", "success");
            loadLoanPage();
        })
        .catch(error => showLoanForeclosureFeedback(error.message, "danger"));
}

function openLoanMove(id) {
    const old = loanIndex.get(id);
    if (!old) return;
    movingLoanId = id;
    document.getElementById("loanMoveForm").reset();
    document.getElementById("loanMoveFeedback").classList.add("d-none");
    document.getElementById("loanMoveDate").max = todayLocal();
    document.getElementById("loanMoveOld").textContent = `Old loan: ${old.lender || old.loan_type_label}`;
    const choices = [...loanIndex.values()].filter(item => item.id !== id && item.is_active && item.status === "active"
        && item.verification_status === "confirmed" && item.remaining_balance != null && item.transferred_balance == null);
    document.getElementById("loanMoveNew").innerHTML = choices.length
        ? choices.map(item => `<option value="${item.id}">${Alfred.escapeHtml(item.loan_type_label)}${item.lender ? ` · ${Alfred.escapeHtml(item.lender)}` : ""}</option>`).join("")
        : `<option value="">No other active loan with a recorded balance</option>`;
    renderLoanMoveTopUp();
    document.getElementById("loanMoveSection").classList.remove("d-none");
    document.getElementById("loanMoveSection").scrollIntoView({ block: "start" });
    document.getElementById("loanMoveNew").focus({ preventScroll: true });
}

function closeLoanMove() {
    movingLoanId = null;
    document.getElementById("loanMoveSection").classList.add("d-none");
}

function renderLoanMoveTopUp() {
    document.getElementById("loanMoveFeedback").classList.add("d-none");  // a corrected amount clears the old error
    const form = document.getElementById("loanMoveForm").elements;
    const loan = loanIndex.get(Number(form.new_loan_id.value));
    document.getElementById("loanMovePriceField").classList.toggle("d-none", loan?.loan_type !== "home");
    const topUp = loan ? Number(loan.principal) - Number(form.paid_to_old.value || 0) - Number(form.other_costs.value || 0) : 0;
    document.getElementById("loanMoveTopUp").textContent = !loan || !form.paid_to_old.value ? "Enter the amount paid to see your top-up."
        : topUp < 0 ? "These amounts are more than the new loan. Check them against both lenders' letters."
        : `Top-up: ${Alfred.formatCurrency(topUp, loan.currency || "INR")} (new loan minus the amount paid and any fees). ALFRED treats it as borrowed money, not income.`;
}

function submitLoanMove(event) {
    event.preventDefault();
    const feedback = document.getElementById("loanMoveFeedback");
    const button = event.currentTarget.querySelector("button[type=submit]");
    const payload = Object.fromEntries(new FormData(event.currentTarget).entries());
    button.disabled = true;
    Alfred.fetchJSON(`/api/loans/${movingLoanId}/move/`, { method: "POST", body: JSON.stringify(payload) })
        .then(data => {
            closeLoanMove();
            showLoanMessage(data.message, "success");
            return loadLoanPage();
        })
        .catch(error => {
            feedback.className = "alert alert-danger mb-0";
            feedback.textContent = error.message;
        })
        .finally(() => { button.disabled = false; });
}

function showLoanForeclosureFeedback(message, tone) {
    const box = document.getElementById("loanForeclosureFeedback");
    box.className = `alert alert-${tone} mb-0`;
    box.textContent = message;
    box.classList.remove("d-none");
}

function showLoanError(error) {
    showLoanMessage(error.message, "danger");
}

function importLoanPdf() {
    const fileInput = document.getElementById("loanPdfFile");
    const files = Array.from(fileInput.files || []);
    if (!files.length) {
        showLoanImportStatus("Choose at least one PDF loan document first.", "warning");
        return;
    }
    if (files.some(file => !file.name.toLowerCase().endsWith(".pdf"))) {
        showLoanImportStatus("Only PDF loan documents are supported.", "warning");
        return;
    }

    const button = document.getElementById("loanImportBtn");
    button.disabled = true;
    Alfred.showUploadProgress("loanImportStatus", {
        phase: "preparing",
        percent: 0,
        current: 1,
        total: files.length,
    });

    Alfred.uploadFilesSequentially(
        files,
        (file, uploadContext) => {
            const formData = new FormData();
            formData.append("file", file);
            return Alfred.uploadJSON("/api/loans/import-pdf/", {
                method: "POST",
                body: formData,
                onUploadState: uploadContext?.reportProgress,
            });
        },
        {
            onProgress: state => Alfred.showUploadProgress("loanImportStatus", state),
        },
    )
        .then(results => {
            const summary = summarizeLoanImportBatch(results);
            if (summary.succeeded.length) {
                fileInput.value = "";
                loadLoanPage();
            }
            showLoanImportStatus(summary.message, summary.tone);
        })
        .catch(error => showLoanImportStatus(error.message, "danger"))
        .finally(() => {
            button.disabled = false;
        });
}

function detectLoansFromExpenses() {
    const button = document.getElementById("loanDetectBtn");
    button.disabled = true;
    button.textContent = "Detecting...";

    Alfred.fetchJSON("/api/loans/detect-from-expenses/", {
        method: "POST",
        body: JSON.stringify({}),
    })
        .then(data => {
            showLoanImportStatus(data.message || "Loan detection completed.", "success");
            loadLoanPage();
        })
        .catch(error => showLoanImportStatus(error.message, "danger"))
        .finally(() => {
            button.disabled = false;
            button.textContent = "Detect from Expenses";
        });
}

function showLoanImportStatus(message, tone) {
    Alfred.setHTML(document.getElementById("loanImportStatus"), `
        <div class="alert alert-${tone} mb-0">${Alfred.escapeHtml(message)}</div>
    `);
}

function summarizeLoanImportBatch(results) {
    const summary = Alfred.summarizeUploadBatch(results, { itemLabel: "loan document", successVerb: "processed" });
    const importedLoans = summary.succeeded.reduce((sum, result) => sum + Number(result.data?.loans?.length || 0), 0);
    const reviewCount = summary.succeeded.filter(result => result.data?.upload?.parser_status !== "parsed").length;
    const documentTypes = [...new Set(
        summary.succeeded
            .map(result => result.data?.document_type)
            .filter(Boolean)
            .map(formatLoanType)
    )];
    const extras = [];

    if (summary.succeeded.length) {
        extras.push(`${Alfred.formatNumber(importedLoans, 0)} loan record${importedLoans === 1 ? "" : "s"} created or updated`);
    }
    if (reviewCount) {
        extras.push(`${reviewCount} saved for review`);
    }
    if (documentTypes.length) {
        extras.push(`types: ${documentTypes.join(", ")}`);
    }

    return {
        ...summary,
        message: extras.length ? `${summary.message} ${extras.join(" | ")}.` : summary.message,
    };
}

function formatLoanType(value) {
    return String(value || "other")
        .replaceAll("_", " ")
        .replace(/\b\w/g, match => match.toUpperCase());
}

function toggleHomeLoanFields() {
    const form = document.getElementById("loanForm");
    const target = document.getElementById("loanHomeFields");
    if (!form || !target) {
        return;
    }
    const isHomeLoan = String(form.elements.loan_type.value || "").toLowerCase() === "home";
    target.classList.toggle("d-none", !isHomeLoan);
    if (!isHomeLoan) {
        form.elements.home_purchase_price.value = 0;
        form.elements.home_down_payment.value = 0;
        form.elements.home_other_upfront_payments.value = 0;
    }
    updateHomeLoanDerivedFields();
}

function updateHomeLoanDerivedFields() {
    const form = document.getElementById("loanForm");
    const summary = document.getElementById("loanHomeAcquisitionSummary");
    const hint = document.getElementById("loanDownPaymentHint");
    if (!form || !summary || !hint) {
        return;
    }

    const isHomeLoan = String(form.elements.loan_type.value || "").toLowerCase() === "home";
    if (!isHomeLoan) {
        form.elements.home_down_payment.readOnly = false;
        hint.textContent = "What you paid yourself. Filled in for you when you give the price.";
        summary.textContent = "For home loans, ALFRED uses the purchase price when you provide it. Otherwise it falls back to financed loan amount plus down payment to estimate the acquisition-cost base.";
        return;
    }

    const principal = Number(form.elements.principal.value || 0);
    const purchasePrice = Number(form.elements.home_purchase_price.value || 0);
    const otherUpfront = Number(form.elements.home_other_upfront_payments.value || 0);
    let downPayment = Number(form.elements.home_down_payment.value || 0);

    if (loanIndex.get(Number(form.elements.id.value))?.transferred_balance != null) {
        form.elements.home_down_payment.readOnly = false;
        hint.textContent = "Enter what you paid upfront when you bought the home.";
        summary.textContent = "This loan was moved from another bank, so ALFRED uses only the purchase price you record. The loan amount is never taken as the home's price.";
        return;
    }

    if (purchasePrice > 0) {
        downPayment = Math.max(purchasePrice - principal, 0);
        form.elements.home_down_payment.value = downPayment ? downPayment.toFixed(2) : "0";
        form.elements.home_down_payment.readOnly = true;
        hint.textContent = purchasePrice >= principal
            ? "The price less the loan."
            : "The price is less than the loan. Check both before you save.";
    } else {
        form.elements.home_down_payment.readOnly = false;
        hint.textContent = "What you paid yourself. Filled in for you when you give the price.";
        downPayment = Number(form.elements.home_down_payment.value || 0);
    }

    const purchaseBase = purchasePrice > 0 ? purchasePrice : Math.max(principal + downPayment, 0);
    const upfrontCash = Math.max(downPayment + otherUpfront, 0);
    const acquisitionCost = Math.max(purchaseBase + otherUpfront, 0);

    summary.textContent = purchasePrice > 0
        ? `The home cost ${Alfred.formatCurrency(acquisitionCost)}: ${Alfred.formatCurrency(principal)} from the loan and ${Alfred.formatCurrency(upfrontCash)} from you.`
        : `Without the price, ALFRED adds the loan and what you paid: ${Alfred.formatCurrency(acquisitionCost)} in all.`;
}

Alfred.onAction({
    openLoanMove: button => openLoanMove(Number(button.dataset.id)),
    editLoan: button => editLoan(Number(button.dataset.id)),
    prepareForeclosure: button => prepareForeclosure(Number(button.dataset.id)),
    deleteLoan: button => deleteLoan(Number(button.dataset.id)),
    setHomeSold: button => setHomeSold(Number(button.dataset.id)),
    setHomeOwned: button => setHomeOwned(Number(button.dataset.id)),
    setHomeSame: button => saveHome(Number(button.dataset.id), { home_check: "same" }),
    toggleLoanSelection: box => toggleLoanSelection(Number(box.dataset.id), box.checked),
});

function renderPrepaymentLoans(loans) {
    ["loanPrepaymentLoan", "loanForeclosurePlanLoan", "loanScenarioLoan"].forEach(id => fillOpenLoans(document.getElementById(id), loans));
}

function fillOpenLoans(select, loans) {
    if (!select) return;
    const chosen = select.value;
    const open = loans.filter(item => item.status === "active" && item.remaining_balance != null);
    select.innerHTML = open.length
        ? open.map(item => `<option value="${item.id}">${Alfred.escapeHtml(item.loan_type_label || formatLoanType(item.loan_type))}${item.lender ? ` · ${Alfred.escapeHtml(item.lender)}` : ""}</option>`).join("")
        : `<option value="">No active loan with a recorded balance</option>`;
    if (open.some(item => String(item.id) === chosen)) select.value = chosen;
}

function submitLoanPrepayment(event) {
    event.preventDefault();
    const target = document.getElementById("loanPrepaymentResult");
    const loanId = document.getElementById("loanPrepaymentLoan").value;
    if (!loanId) return;
    const params = new URLSearchParams({ amount: document.getElementById("loanPrepaymentAmount").value, mode: document.getElementById("loanPrepaymentMode").value });
    const expected = document.getElementById("loanPrepaymentReturn").value;
    if (expected !== "") params.set("expected_return", expected);
    Alfred.fetchJSON(`/api/loans/${loanId}/prepayment/?${params}`).then(data => {
        const money = value => Alfred.formatCurrency(value, data.currency || "INR");
        const after = data.mode === "closes_loan"
            ? "This closes the loan."
            : `${data.after.months} months left at ${money(data.after.emi)} a month (now ${data.baseline.months} at ${money(data.baseline.emi)}).`;
        const compare = data.versus_investing ? `<p class="mb-1" id="loanPrepaymentCompare">${{
            prepay: "Prepaying comes out ahead", invest: "Investing comes out ahead", equal: "Both come out the same" }[data.versus_investing.better]}
            by about ${money(data.versus_investing.difference)} at the end of the original ${data.versus_investing.horizon_months} months,
            if investing earned ${Alfred.escapeHtml(String(data.versus_investing.expected_annual_return_percent))}% a year.</p>` : "";
        const tone = { short: "danger", thin: "warning", kept: "success" }[data.liquidity.status] || "secondary";
        Alfred.setHTML(target, `
            <div class="mini-card" id="loanPrepaymentSummary">
                <p class="mb-1"><strong>Saves ${money(data.interest_saved)} in interest${data.months_saved ? ` and ${data.months_saved} months` : ""}.</strong> ${after}</p>
                ${compare}
                <p class="mb-1 text-${tone}-emphasis" id="loanPrepaymentLiquidity">${Alfred.escapeHtml(data.liquidity.detail)}</p>
                <ul class="small muted mb-0">${data.assumptions.map(item => `<li>${Alfred.escapeHtml(item)}</li>`).join("")}</ul>
            </div>`);
    }).catch(error => Alfred.setHTML(target, `<div class="alert alert-danger mb-0" role="alert">${Alfred.escapeHtml(error.message)}</div>`));
}

// FIN2-004: the same loans, month, money and interest rule for every way; read only.
function submitLoanStrategies(event) {
    event.preventDefault();
    const target = document.getElementById("loanStrategyResult");
    const value = id => document.getElementById(id).value;
    const params = new URLSearchParams({ monthly_extra: value("loanStrategyExtra") || "0", lump_sum: value("loanStrategyLump") || "0",
        foreclosure_fee_percent: value("loanStrategyFee") || "0" });
    if (value("loanStrategyRate") !== "") params.set("consolidation_rate", value("loanStrategyRate"));
    Alfred.fetchJSON(`/api/loans/strategies/?${params}`).then(data => {
        const e = Alfred.escapeHtml, money = amount => Alfred.formatCurrency(amount);
        if (!data.loans.length) {
            Alfred.setHTML(target, `<p class="mb-0" id="loanStrategyEmpty">No confirmed rupee loan with a recorded balance, rate and EMI to compare.</p>`);
            return;
        }
        const rows = data.strategies.map(item => item.status === "ok"
            ? `<tr data-strategy="${e(item.key)}"><th scope="row">${e(item.title)}</th><td>${e(item.debt_free)}</td><td class="text-end">${item.months}</td>
                <td class="text-end">${money(item.total_interest)}</td><td class="text-end">${money(item.total_paid)}</td>
                <td>${item.order.map(step => `${e(step.name)} (${e(step.month)})`).join(", ")}${Number(item.fees) ? `; fees ${money(item.fees)}` : ""}</td></tr>`
            : `<tr data-strategy="${e(item.key)}"><th scope="row">${e(item.title)}</th><td colspan="5">${item.status === "never_repaid"
                ? `Never repaid: ${e(item.loan)} does not cover its interest on this plan.` : e(item.reason)}</td></tr>`).join("");
        const a = data.assumptions;
        Alfred.setHTML(target, `
            <div class="table-responsive"><table class="table table-sm" id="loanStrategyTable">
                <caption>${data.loans.length} loan(s) from ${e(a.start)}; ${money(a.monthly_budget)} a month (EMIs ${money(a.monthly_emis)} + extra ${money(a.monthly_extra)})</caption>
                <thead><tr><th scope="col">Way</th><th scope="col">Debt-free in</th><th scope="col" class="text-end">Months</th>
                    <th scope="col" class="text-end">Interest</th><th scope="col" class="text-end">Total paid</th><th scope="col">Loans cleared</th></tr></thead>
                <tbody>${rows}</tbody></table></div>
            <ul class="small mb-0" id="loanStrategyNotes">
                <li>${e(a.interest)} Your lender may accrue daily, so real figures differ slightly.</li>
                <li>"Each loan on its own EMI" and "Lump-sum prepayment" spend only your EMIs; the others also spend the extra each month.</li>
                ${data.left_out.map(item => `<li>Left out: ${e(item.name)} (${e(item.reason)}).</li>`).join("")}
                ${data.other_currency_loans ? `<li>${data.other_currency_loans} loan(s) in another currency are left out; nothing is converted.</li>` : ""}
            </ul>`);
    }).catch(error => Alfred.setHTML(target, `<div class="alert alert-danger mb-0" role="alert">${Alfred.escapeHtml(error.message)}</div>`));
}

// FIN2-006: two choices side by side on the person's recorded figures; read only.
function showScenarioFields() {
    const kind = document.getElementById("loanScenarioKind")?.value;
    document.querySelectorAll("[data-scenario-for]").forEach(box => {
        const shown = box.dataset.scenarioFor.split(" ").includes(kind);
        box.hidden = !shown;
        box.querySelectorAll("input, select").forEach(input => { input.disabled = !shown; });
    });
}

function submitLoanScenario(event) {
    event.preventDefault();
    const target = document.getElementById("loanScenarioResult");
    const params = new URLSearchParams();
    new FormData(event.target).forEach((value, key) => { if (value !== "") params.set(key, value); });
    Alfred.fetchJSON(`/api/loans/scenarios/?${params}`).then(data => {
        const e = Alfred.escapeHtml, money = amount => amount == null ? "Not known" : Alfred.formatCurrency(amount, data.currency || "INR");
        const [a, b] = data.options;
        const plain = value => value == null ? "Not known" : e(String(value));
        const rows = [
            ["Monthly cash flow", item => money(item.monthly_cash_flow)],
            ["Total interest", item => money(item.total_interest)],
            ["Total repaid or paid", item => money(item.total_repaid)],
            ["Months to finish", item => plain(item.months)],
            ["Fees", item => money(item.fees)],
            ["Free money left (after card debt and unpaid bills)", item => money(item.cash_after)],
            ["Emergency reserve (months of what you need)", item => plain(item.emergency_months)],
            ["Loan payments as % of income", item => item.debt_to_income == null ? "Not known" : `${e(String(item.debt_to_income))}%`],
            ...(a.wealth_at_horizon != null ? [["Value at the end of the same period", item => money(item.wealth_at_horizon)]] : []),
            ["Risk", item => item.risk.map(e).join(" ")],
        ].map(([label, cell]) => `<tr><th scope="row">${label}</th><td>${cell(a)}</td><td>${cell(b)}</td></tr>`).join("");
        const notes = [...a.notes, ...b.notes, data.assumptions.interest].map(item => `<li>${e(item)}</li>`).join("");
        Alfred.setHTML(target, `
            <div class="table-responsive"><table class="table table-sm" id="loanScenarioTable">
                <caption>${e(data.title)}. Money going out each month is shown with a minus sign.</caption>
                <thead><tr><th scope="col">Measure</th><th scope="col">${e(a.title)}</th><th scope="col">${e(b.title)}</th></tr></thead>
                <tbody>${rows}</tbody></table></div>
            <ul class="small mb-0" id="loanScenarioNotes">${notes}</ul>`);
    }).catch(error => Alfred.setHTML(target, `<div class="alert alert-danger mb-0" role="alert">${Alfred.escapeHtml(error.message)}</div>`));
}

// FIN2-005: monthly foreclosure-fund plan for one loan; read only.
function submitForeclosurePlan(event) {
    event.preventDefault();
    const target = document.getElementById("loanForeclosurePlanResult");
    const loanId = document.getElementById("loanForeclosurePlanLoan").value;
    if (!loanId) return;
    const params = new URLSearchParams({ saving: document.getElementById("loanForeclosurePlanSaving").value });
    const fee = document.getElementById("loanForeclosurePlanFee").value;
    if (fee !== "") params.set("fee_percent", fee);
    Alfred.fetchJSON(`/api/loans/${loanId}/foreclosure-plan/?${params}`).then(data => {
        const e = Alfred.escapeHtml, money = amount => Alfred.formatCurrency(amount, data.currency || "INR");
        const missing = data.missing.length ? `<p class="small mb-2" id="loanForeclosurePlanMissing">Not on file: ${data.missing.map(e).join("; ")}.</p>` : "";
        if (data.status !== "ok") {
            Alfred.setHTML(target, `${missing}<div class="alert alert-warning mb-0" role="note">${e(data.detail)}</div>`);
            return;
        }
        const r = data.recommendation, keep = data.keep_emi, fees = data.fees;
        const best = data.options.find(item => item.saving === r.saving) || null;
        const verdict = r.plan === "save_and_close"
            ? `Save ${money(r.saving)} a month and close the loan in ${e(r.closes)}.` : e(r.text);
        const rows = data.options.map(item => `<tr${item === best ? ' class="table-active"' : ""}><th scope="row">${money(item.saving)}</th><td>${e(item.closes)}${item.before_lock_in ? " (inside the lock-in)" : ""}</td>
            <td class="text-end">${money(item.interest_avoided)}</td><td class="text-end">${money(item.fee)}</td><td class="text-end">${money(item.net_saving)}</td>
            <td class="text-end">${money(item.left_after_closing)}</td>
            <td>${item.part_prepay ? `${e(item.part_prepay.closes)}, ${item.part_prepay.net_saving < 0 ? `costs ${money(-item.part_prepay.net_saving)} more` : `saves ${money(item.part_prepay.net_saving)}`} after charges` : "Not repaid"}</td></tr>`).join("");
        const emergency = { kept: `Emergency fund: ${e(String(data.emergency.runway_months))} months of what you need, after card debt and unpaid bills (target ${e(String(data.emergency.target_months))}).`,
            build_first: `Emergency fund: only ${e(String(data.emergency.runway_months))} months of what you need, after card debt and unpaid bills, under the ${e(String(data.emergency.target_months))}-month target.`,
            unknown: "Emergency fund: not enough recorded balances and spending to check it." }[data.emergency.status];
        const month = best ? `<details class="chart-table" id="loanForeclosurePlanMonths"><summary>Month-by-month plan at ${money(best.saving)} a month</summary>
            <div class="table-responsive" tabindex="0"><table class="table table-sm mb-0"><caption>Month 1 is next month</caption>
            <thead><tr><th scope="col">Month</th><th scope="col" class="text-end">EMI</th><th scope="col" class="text-end">Interest</th><th scope="col" class="text-end">Loan left</th><th scope="col" class="text-end">Your fund</th><th scope="col">Step</th></tr></thead>
            <tbody>${best.rows.map(row => `<tr><th scope="row">${row.month}</th><td class="text-end">${money(row.emi)}</td><td class="text-end">${money(row.interest)}</td>
                <td class="text-end">${money(row.balance)}</td><td class="text-end">${money(row.fund)}</td><td>${row.closes ? `Close: pay ${money(row.balance)} + charge ${money(row.fee)}` : "Pay EMI, save"}</td></tr>`).join("")}</tbody></table></div></details>` : "";
        const goal = data.tracking.goal
            ? `Tracking: your goal "${e(data.tracking.goal.name)}" holds ${money(data.tracking.goal.saved)}, counted as already saved.`
            : `Tracking: create a savings goal named "${e(data.tracking.suggested_goal_name)}" in Budgets and the plan will count what you put in it.`;
        Alfred.setHTML(target, `
            <div class="mini-card mb-3" id="loanForeclosurePlanSummary">
                <p class="mb-1"><strong>${verdict}</strong></p>
                <p class="mb-1">Keeping the EMI: ${money(keep.interest)} interest, last EMI in ${e(keep.closes)}.</p>
                ${data.lock_in_ends ? `<p class="mb-1" id="loanForeclosurePlanLockIn">Lock-in: your contract allows closing from ${e(data.lock_in_ends)}.</p>` : ""}
                ${data.contract?.prepayment_restrictions ? `<p class="mb-1">Prepayment restrictions: ${e(data.contract.prepayment_restrictions)}.</p>` : ""}
                <p class="mb-1" data-fee-basis="${e(fees.basis)}">Foreclosure charge: ${e(String(fees.percent))}% + ${e(String(fees.gst_percent))}% GST, <strong>${{verified: "verified", rule: "no charge under RBI rules"}[fees.basis] || "estimated"}</strong>. ${e(fees.source)}</p>
                <p class="mb-1">${emergency}</p>
                <p class="mb-0 small">${goal} Payments recorded this year: ${data.tracking.payments_this_year} (${money(data.tracking.paid_this_year)}).</p>
            </div>
            ${missing}
            <div class="table-responsive"><table class="table table-sm" id="loanForeclosurePlanTable">
                <caption>${e(data.loan.name)}: ${money(data.loan.balance)} left at ${e(data.loan.rate)}%, EMI ${money(data.loan.emi)}</caption>
                <thead><tr><th scope="col">Save a month</th><th scope="col">Closes</th><th scope="col" class="text-end">Interest avoided</th><th scope="col" class="text-end">Charge</th>
                    <th scope="col" class="text-end">Net saving</th><th scope="col" class="text-end">Left after closing</th><th scope="col">Part-prepaying instead</th></tr></thead>
                <tbody>${rows}</tbody></table></div>
            ${month}
            <ul class="small mb-0">${data.rules.map(rule => `<li>${e(rule)}</li>`).join("")}</ul>`);
    }).catch(error => Alfred.setHTML(target, `<div class="alert alert-danger mb-0" role="alert">${Alfred.escapeHtml(error.message)}</div>`));
}

// FIN2-003: card dues, read from the owner's own statements; writes happen only on the owner's submit.
const CARD_STATUS = { missed: "Missed payment", paid_late: "Paid in full, late", revolving: "Carrying a balance", minimum_paid: "Minimum paid, not in full",
    due_soon: "Due soon", upcoming: "Upcoming", paid_in_full: "Paid in full" };

function showCardFeedback(message, tone) {
    const box = document.getElementById("creditCardFeedback");
    box.className = `alert alert-${tone} mt-3`;
    box.textContent = message;
}

function loadCreditCards() {
    const list = document.getElementById("creditCardList");
    if (!list) return Promise.resolve();
    return Alfred.fetchJSON("/api/loans/cards/").then(data => {
        const e = Alfred.escapeHtml;
        // What the person chose or typed and has not saved yet stays through the redraw.
        const typed = [...document.querySelectorAll("#cardStatementCard, #cardTransferStatement, #creditCardTable input")]
            .filter(field => field.matches("select") || field.value !== field.defaultValue).map(field => [field.id, field.value]);
        Alfred.setHTML(document.getElementById("creditCardFlags"), data.flags.map(flag =>
            `<div class="alert alert-${flag.status === "missed" ? "danger" : "warning"} mb-2" role="note"><strong>${e(flag.card)}:</strong> ${e(flag.text)}</div>`).join(""));
        const open = data.cards.filter(card => !card.closed);
        document.getElementById("cardStatementCard").innerHTML = open.length
            ? open.map(card => `<option value="${card.card}">${e(card.name)}</option>`).join("") : `<option value="">No open Credit Card account</option>`;
        const withStatement = data.cards.filter(card => card.statement && Number(card.statement.left) > 0);
        document.getElementById("cardTransferStatement").innerHTML = withStatement.length
            ? withStatement.map(card => `<option value="${card.statement.id}">${e(card.name)}</option>`).join("") : `<option value="">No card balance left to move</option>`;
        if (!data.cards.length) {
            list.innerHTML = `<div class="empty-state">No credit cards yet. Add each card under Bank accounts with the type Credit Card.</div>`;
            return;
        }
        const rows = data.cards.map(card => {
            const money = value => value == null ? "Not known" : Alfred.formatCurrency(value, card.currency);
            const s = card.statement;
            if (!s) return `<tr data-card="${card.card}"><th scope="row">${e(card.name)}${card.closed ? " (closed)" : ""}</th><td colspan="6">No statement recorded</td></tr>`;
            const cost = s.status === "paid_in_full" ? (s.cost_estimate == null ? "Add the day you paid" : money(0)) : s.cost_estimate == null ? "Not known (record the APR)" : `${money(s.cost_estimate)} (estimate${s.late_fee_unknown ? ", late fee not known" : ""})`;
            return `<tr data-card="${card.card}"><th scope="row">${e(card.name)}${card.closed ? " (closed)" : ""}</th><td>${e(s.due_date)}</td>
                <td class="text-end">${money(s.total_due)}</td><td class="text-end">${money(s.minimum_due)}</td><td class="text-end">${money(s.paid)}</td>
                <td>${CARD_STATUS[s.status] || e(s.status)}</td><td class="text-end">${cost}</td>
                <td><label class="visually-hidden" for="cardPay${s.id}">Paid so far on ${e(card.name)}</label>
                    <div class="input-group input-group-sm"><input class="form-control" id="cardPay${s.id}" type="number" min="0" step="0.01" value="${e(String(s.paid))}">
                    <input class="form-control" id="cardPaidOn${s.id}" type="date" aria-label="Day you paid ${e(card.name)}" value="${e(s.paid_on || "")}">
                    <button class="btn btn-outline-primary" type="button" data-card-pay="${s.id}">Save</button></div></td></tr>`;
        }).join("");
        Alfred.setHTML(list, `<div class="table-responsive"><table class="table table-sm" id="creditCardTable">
            <caption>Latest statement of each card; costs are estimates of one month of interest and charges with 18% GST if not paid in full.</caption>
            <thead><tr><th scope="col">Card</th><th scope="col">Due</th><th scope="col" class="text-end">Total due</th><th scope="col" class="text-end">Minimum</th>
            <th scope="col" class="text-end">Paid</th><th scope="col">Status</th><th scope="col" class="text-end">Cost if not paid in full</th><th scope="col">Record a payment</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`);
        typed.forEach(([id, value]) => {
            const field = document.getElementById(id);
            if (field && (field.matches("input") || [...field.options].some(option => option.value === value))) field.value = value;
        });
        list.querySelectorAll("[data-card-pay]").forEach(button => button.addEventListener("click", () => recordCardPayment(button)));
    }).catch(error => showCardFeedback(error.message, "danger"));
}

function submitCardStatement(event) {
    event.preventDefault();
    const form = event.currentTarget, button = form.querySelector('button[type="submit"]');
    const payload = {};
    new FormData(form).forEach((value, key) => { payload[key] = value === "" ? null : value; });
    payload.amount_paid = payload.amount_paid || "0";
    button.disabled = true;
    Alfred.fetchJSON("/api/loans/cards/statements/", { method: "POST", body: JSON.stringify(payload) })
        .then(() => { showCardFeedback("Statement saved.", "success"); form.reset(); return loadCreditCards(); })
        .catch(error => showCardFeedback(error.message, "danger"))
        .finally(() => { button.disabled = false; });
}

function recordCardPayment(button) {
    const id = button.dataset.cardPay, field = document.getElementById(`cardPay${id}`);
    if (field.value === "") {
        showCardFeedback("Enter what you have paid so far. Type 0 if you have paid nothing.", "warning");
        field.focus();
        return;
    }
    button.disabled = true;
    const paidOn = document.getElementById(`cardPaidOn${id}`);
    Alfred.fetchJSON(`/api/loans/cards/statements/${id}/`, { method: "PATCH", body: JSON.stringify({ amount_paid: field.value, paid_on: paidOn.value || null }) })
        .then(() => { field.defaultValue = field.value; paidOn.defaultValue = paidOn.value; showCardFeedback("Payment recorded.", "success"); return loadCreditCards(); })
        .catch(error => { button.disabled = false; showCardFeedback(error.message, "danger"); });
}

function submitCardTransfer(event) {
    event.preventDefault();
    const target = document.getElementById("creditCardTransferResult");
    const id = document.getElementById("cardTransferStatement").value;
    if (!id) return;
    const value = key => document.getElementById(key).value;
    const params = new URLSearchParams({ monthly_payment: value("cardTransferPayment"), fee_percent: value("cardTransferFee") || "0",
        promo_rate: value("cardTransferRate") || "0", promo_months: value("cardTransferMonths") || "0" });
    Alfred.fetchJSON(`/api/loans/cards/statements/${id}/balance-transfer/?${params}`).then(data => {
        const e = Alfred.escapeHtml, money = amount => Alfred.formatCurrency(amount, data.currency);
        const rows = data.options.map(item => item.status === "ok"
            ? `<tr><th scope="row">${e(item.title)}</th><td class="text-end">${item.months}</td><td class="text-end">${money(item.interest_and_gst)}</td>
                <td class="text-end">${money(item.fees)}</td><td class="text-end">${money(item.total_cost)}</td></tr>`
            : `<tr><th scope="row">${e(item.title)}</th><td colspan="4">${e(item.detail)}</td></tr>`).join("");
        Alfred.setHTML(target, `${data.better ? `<p class="mb-2"><strong>${e(data.better)} costs less.</strong></p>` : ""}
            <div class="table-responsive"><table class="table table-sm" id="creditCardTransferTable"><caption>Same balance and monthly payment on both</caption>
            <thead><tr><th scope="col">Choice</th><th scope="col" class="text-end">Months</th><th scope="col" class="text-end">Interest and GST</th>
            <th scope="col" class="text-end">Fees</th><th scope="col" class="text-end">Total cost</th></tr></thead><tbody>${rows}</tbody></table></div>
            <ul class="small mb-0">${data.assumptions.map(text => `<li>${e(text)}</li>`).join("")}</ul>`);
    }).catch(error => Alfred.setHTML(target, `<div class="alert alert-danger mb-0" role="alert">${Alfred.escapeHtml(error.message)}</div>`));
}
