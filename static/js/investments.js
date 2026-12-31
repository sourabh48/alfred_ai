let allocationChart;
let growthChart;

document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("investmentRoot")) {
        return;
    }

    document.getElementById("investmentForm").addEventListener("submit", submitInvestmentForm);
    document.getElementById("uploadInvestmentPdfBtn").addEventListener("click", uploadInvestmentPdfs);
    loadInvestmentDashboard();
    initInvestmentReviewAlerts();
    initInvestmentValueAlerts();
    initResearchJournal();
    initLookThrough();
    Alfred.enableLiveRefresh("investments-live", loadInvestmentDashboard, { rootId: "investmentRoot" });
});

function initInvestmentReviewAlerts() {
    const form=document.getElementById('investmentReviewForm');
    if (!form) return;
    const enabled=document.getElementById('investmentReviewEnabled'), days=document.getElementById('investmentReviewDays');
    const check=document.getElementById('investmentReviewCheck'), status=document.getElementById('investmentReviewStatus');
    const list=document.getElementById('investmentReviewItems');
    let policy=null, pending=false, active=true;
    function controls() {
        form.querySelector('button[type="submit"]').disabled=pending || !policy;
        check.disabled=pending || !policy?.enabled;
        enabled.disabled=pending || !policy; days.disabled=pending || !policy;
        list.querySelectorAll('button').forEach(button=>{button.disabled=pending;});
        form.setAttribute('aria-busy',String(pending));
    }
    function render(data) {
        policy=data; enabled.checked=data.enabled; days.value=String(data.days); list.replaceChildren();
        status.textContent=`${data.enabled ? 'Reminders on' : 'Reminders off'} · ${data.items.length} reminders · ${data.checked_at ? `last checked ${new Date(data.checked_at).toLocaleString()}` : 'not checked'}.`;
        if (data.unassessed_records) status.textContent+=` ${data.unassessed_records} future-dated records could not be assessed.`;
        for (const item of data.items) {
            const row=document.createElement('li'); row.className='mb-3';
            const text=document.createElement('p'); text.className='mb-1';
            text.textContent=`${item.name} · ${item.status} · record last edited ${new Date(item.source_updated_at).toLocaleString()}. This does not verify its price.`;
            const link=document.createElement('a'); link.href=item.url; link.textContent='Review owned record'; row.append(text,link);
            if (['unread','read'].includes(item.status)) {
                for (const [action,label] of [['read','Mark read'],['dismiss','Dismiss']]) {
                    if (action==='read' && item.status==='read') continue;
                    const button=document.createElement('button'); button.type='button'; button.className='btn btn-outline-secondary btn-sm ms-2';
                    button.textContent=label; button.addEventListener('click',()=>perform({action,id:item.id})); row.append(button);
                    button.setAttribute('aria-label',`${label}: ${item.name}`);
                }
            }
            list.append(row);
        }
    }
    async function perform(payload) {
        if (pending || !active) return;
        pending=true; controls();
        try {
            const data=await Alfred.fetchJSON('/api/investments/review-alerts/',payload ? {method:'POST',body:JSON.stringify({...payload,revision:policy.revision})} : {});
            if (active) render(data);
        } catch (error) {
            if (!active) return;
            status.textContent=`${error.message} Reload reminders before retrying; your form choice is preserved.`;
            if ([401,403].includes(error.status)) { list.replaceChildren(); policy=null; enabled.checked=false; }
        } finally { pending=false; if (active) controls(); }
    }
    form.addEventListener('submit',event=>{event.preventDefault();perform({action:'configure',enabled:enabled.checked,days:Number(days.value),consent:enabled.checked});});
    check.addEventListener('click',()=>perform({action:'evaluate'}));
    window.addEventListener('pagehide',()=>{active=false; policy=null; enabled.checked=false; list.replaceChildren(); controls();});
    window.addEventListener('pageshow',event=>{if(event.persisted){active=true; perform();}});
    perform();
}

// INV-07: limits on a holding's value, in its own currency; the hourly bots report a crossed one on Home.
function initInvestmentValueAlerts() {
    const form=document.getElementById('investmentValueForm');
    if (!form) return;
    const holding=document.getElementById('investmentValueHolding'), below=document.getElementById('investmentValueBelow');
    const above=document.getElementById('investmentValueAbove'), status=document.getElementById('investmentValueStatus');
    const list=document.getElementById('investmentValueItems'), save=form.querySelector('button[type="submit"]');
    const words={below:'Below your limit', above:'Above your limit', inside:'Within your limits', unknown:'Not checked'};
    let data=null, pending=false;
    const money=(amount,currency)=>amount===null ? 'none' : Alfred.formatCurrency(amount,currency);
    function render(next) {
        data=next;
        const chosen=holding.value;
        holding.replaceChildren(...data.holdings.map(item=>new Option(`${item.name} (${item.currency})`,String(item.id))));
        if (chosen) holding.value=chosen;
        list.replaceChildren();
        for (const item of data.items) {
            const row=document.createElement('li'); row.className='mb-3';
            const text=document.createElement('p'); text.className='mb-1';
            text.textContent=`${item.name}: ${words[item.status]}. Now ${item.value===null ? 'unknown' : money(item.value,item.currency)}`
                +`${item.nav_date ? ` (fund price of ${item.nav_date})` : ''}; below ${money(item.below,item.currency)}, above ${money(item.above,item.currency)}.`
                +(item.reason ? ` ${item.reason}` : '');
            const clear=document.createElement('button'); clear.type='button'; clear.className='btn btn-outline-secondary btn-sm';
            clear.textContent='Remove limit'; clear.setAttribute('aria-label',`Remove limit: ${item.name}`);
            clear.addEventListener('click',()=>perform({action:'clear',id:item.id}));
            row.append(text,clear); list.append(row);
        }
        status.textContent=!data.holdings.length ? 'Add a holding first.' : data.items.length ? `${data.items.length} value ${data.items.length===1 ? 'limit' : 'limits'} set.` : 'No value limits yet.';
    }
    async function perform(payload) {
        if (pending) return;
        pending=true; save.disabled=true; list.querySelectorAll('button').forEach(button=>{button.disabled=true;});
        try {
            render(await Alfred.fetchJSON('/api/investments/value-alerts/',payload ? {method:'POST',body:JSON.stringify({...payload,revision:data.revision})} : {}));
            if (payload?.action==='set') { below.value=''; above.value=''; status.textContent+=' Limit saved.'; }
        } catch (error) {
            status.textContent=`${error.message} Your entries are kept; reload the page if limits changed elsewhere.`;
        } finally {
            pending=false; save.disabled=!data?.holdings.length; list.querySelectorAll('button').forEach(button=>{button.disabled=false;});
        }
    }
    form.addEventListener('submit',event=>{
        event.preventDefault();
        perform({action:'set',id:Number(holding.value),below:below.value.trim() || null,above:above.value.trim() || null});
    });
    perform();
}

function loadInvestmentDashboard() {
    return Promise.all([
        Alfred.fetchJSON("/api/investments/summary/"),
        Alfred.fetchJSON("/api/investments/allocation/"),
        Alfred.fetchJSON("/api/investments/growth/"),
        Alfred.fetchJSON("/api/investments/import-uploads/"),
    ])
        .then(([summaryData, allocationData, growthData, importUploads]) => {
            renderInvestmentHero(summaryData);
            renderInvestmentSummary(summaryData);
            renderAllocationChart(allocationData, summaryData.summary || {});
            renderGainsChart(summaryData.positions || []);
            renderGrowthChart(growthData);
            renderInvestmentRecommendations(summaryData.analysis?.recommendations || [], summaryData.market_context?.suggestions || []);
            if (summaryData.analysis?.risk_basis) document.getElementById("investmentGuidanceBasis").textContent = summaryData.analysis.risk_basis;
            renderInvestmentGrounding(summaryData.grounding || {});
            renderInvestmentWatchlist(summaryData.watchlist || {});
            renderBeginnerGuide(summaryData.beginner || {});
            renderInvestmentPositions(summaryData.positions || []);
            fillPacketHoldings(summaryData.positions || []);
            fillLookThroughHoldings(summaryData.positions || []);
            renderInvestmentImports(importUploads || []);
            Alfred.clearPageAlert("investmentRoot");
        })
        .catch(error => {
            Alfred.upsertPageAlert("investmentRoot", error.message, "danger");
        });
}

function riskWords(level) {
    return { LOW: "Low", MODERATE: "Medium", MEDIUM: "Medium", HIGH: "High", "VERY HIGH": "Very high" }[String(level || "").toUpperCase()] || "Not known yet";
}

function renderInvestmentHero(data) {
    const summary = data.summary || {};
    const analysis = data.analysis || {};
    const watchlistItems = data.watchlist?.items || [];
    const copyParts = [
        `${summary.positions || 0} ${summary.positions === 1 ? "holding" : "holdings"}`,
    ];

    if (watchlistItems.length) {
        copyParts.push(`${watchlistItems.length} funds to watch`);
    }
    const otherPositions = (summary.other_currencies || []).reduce((count, group) => count + group.positions, 0);
    if (otherPositions) {
        copyParts.push(`${otherPositions} in other currencies, not in this total`);
    }

    document.getElementById("investmentHeroValue").textContent = Alfred.formatCurrency(summary.total_value || 0);
    document.getElementById("investmentHeroRisk").textContent = riskWords(analysis.risk_level || summary.risk);
    document.getElementById("investmentHeroCopy").textContent = copyParts.join(", ");
}

function renderInvestmentSummary(data) {
    const summary = data.summary || {};
    const analysis = data.analysis || {};
    const cards = [
        { title: "Invested", value: Alfred.formatCurrency(summary.total_invested || 0), copy: "What you have paid in" },
        ...(!summary.yearly_return?.counted ? [] : [{ title: "Earned a year", value: summary.yearly_return.percent == null ? "No single rate" : `${Alfred.formatNumber(summary.yearly_return.percent)}%`,
          copy: `${summary.yearly_return.counted} of ${summary.yearly_return.of} holdings, those whose payments and withdrawals match the invested amount. ${summary.yearly_return.percent == null ? "Together their dates and amounts fit no single yearly rate." : "It says nothing about future returns."}` }]),
        { title: "Gain or loss so far", value: Alfred.formatCurrency(summary.gain_loss || 0), copy: "Worth now minus what you put in. Money you already took out is not counted.",
          calc: [`Latest value ${Alfred.formatCurrency(summary.total_value || 0)} − invested ${Alfred.formatCurrency(summary.total_invested || 0)} = ${Alfred.formatCurrency(summary.gain_loss || 0)}`] },
        { title: "Monthly SIP", value: Alfred.formatCurrency(summary.monthly_sip || 0), copy: "What you invest every month" },
        { title: "How well spread", value: analysis.risk_level === "UNKNOWN" ? "Not known yet" : `${Alfred.formatNumber(analysis.diversification_score || 0, 0)} / 100`, copy: "Higher means your money sits in more kinds of investment" },
        ...(summary.other_currencies || []).map(group => ({
            title: `Held in ${Alfred.escapeHtml(group.currency)}`,
            value: group.approximate && Alfred.showHomeCurrency() ? `${Alfred.formatApproximate(group.approximate, "total_value")} <small class="text-muted">(${Alfred.formatCurrency(group.total_value, group.currency)})</small>` : Alfred.formatCurrency(group.total_value, group.currency),
            copy: `${group.positions} ${group.positions === 1 ? "holding" : "holdings"}, put in ${Alfred.formatCurrency(group.total_invested, group.currency)}. Kept out of rupee totals.${group.approximate ? ` ${Alfred.formatApproximate(group.approximate, "total_value")} in your currency.` : ""} ${Alfred.approximateNote(summary.display_currency)}`,
        })),
    ];
    const display = summary.display_currency || {};
    if (display.totals?.total_value != null) {
        cards.push({ title: `All holdings in ${Alfred.escapeHtml(display.currency)}`, value: Alfred.formatApproximate({ currency: display.currency, total_value: display.totals.total_value }, "total_value"),
            copy: Alfred.approximateNote(display) });
    }

    Alfred.setHTML(document.getElementById("investmentSummaryCards"), cards.map(card => `
        <article class="surface-card">
            <p class="metric-kicker">${card.title}</p>
            <h2 class="metric-value">${card.value}</h2>
            <p class="metric-caption">${card.copy}</p>
            ${Alfred.calcDetails(card.calc)}
        </article>
    `).join(""));
}

let gainsChart;
// Gain or loss of each rupee holding: both figures and the sign are the server's. Bars above the line gained, below it lost.
function renderGainsChart(positions) {
    const canvas = document.getElementById("gainsChart"), empty = document.getElementById("gainsEmpty");
    if (!canvas) return;
    const rows = positions.filter(item => !item.currency || item.currency === "INR").filter(item => Number(item.invested_amount) > 0).slice(0, 12);
    canvas.parentElement.hidden = !rows.length; empty.hidden = Boolean(rows.length);
    const table = document.querySelector('details.chart-table[data-chart="gainsChart"]');
    if (table) table.hidden = !rows.length;
    if (!rows.length) { gainsChart?.destroy(); gainsChart = null; return; }
    const short = name => name.length > 26 ? `${name.slice(0, 25)}…` : name;
    canvas.parentElement.style.height = `${Math.max(160, 56 + rows.length * 38)}px`;  // one readable row a holding
    gainsChart = Alfred.renderChart(gainsChart, canvas, {
        type: "bar",
        data: {
            labels: rows.map(item => item.asset_name),
            datasets: [{
                label: "Gain or loss",
                data: rows.map(item => Number(item.gain_loss)),
                alfredGains: rows.map(item => item.gain_loss_percent == null ? "" : `${Number(item.gain_loss_percent) > 0 ? "+" : Number(item.gain_loss_percent) < 0 ? "−" : ""}${Alfred.formatNumber(Math.abs(item.gain_loss_percent), 1)}%`),
            }],
        },
        options: {
            indexAxis: "y",
            plugins: { legend: { display: false } },
            scales: { y: { ticks: { callback(value) { return short(this.getLabelForValue(value)); } } }, x: { beginAtZero: true, grace: "18%" } },
        },
    });
}

function renderAllocationChart(data, summary) {
    const canvas = document.getElementById("allocationChart");
    allocationChart = Alfred.renderChart(allocationChart, canvas, {
        type: "doughnut",
        data: {
            labels: data.labels,
            datasets: [{
                data: data.values,
                borderWidth: 0,
                alfredCentre: data.values.length ? { text: Alfred.formatCurrency(summary.total_value), label: "total value" } : null,
            }],
        },
        options: {
            plugins: { legend: { position: "bottom", labels: { generateLabels(chart) {  // each name with its part of the whole
                const parts = data.values.map(Number), whole = parts.reduce((sum, value) => sum + value, 0);
                return Chart.overrides.doughnut.plugins.legend.labels.generateLabels(chart).map(item => ({ ...item, text: whole ? `${item.text} ${Alfred.formatNumber(parts[item.index] / whole * 100, 1)}%` : item.text }));
            } } } },
            cutout: "76%",
        },
    });
}

function renderGrowthChart(data) {
    const canvas = document.getElementById("growthChart");
    const status = document.getElementById("investmentGrowthStatus");
    const unavailable = data.available === false;
    status.textContent = unavailable ? data.unavailable_reason : "";
    status.hidden = !unavailable;
    canvas.hidden = unavailable;
    if (unavailable) {
        growthChart?.destroy();
        growthChart = null;
        return;
    }

    growthChart = Alfred.renderChart(growthChart, canvas, {
        type: "line",
        data: {
            labels: data.labels,
            datasets: [{
                label: "Projected value",
                data: data.values,
                fill: true,
                borderDash: [7, 5],  // dashed: worked out from your assumptions, not recorded
                tension: 0.3,
            }, { label: "Today's value plus your SIPs", data: data.put_in, alfredThin: true, alfredQuiet: true }],
        },
    });
}

function renderInvestmentRecommendations(items, marketItems) {
    const target = document.getElementById("investmentRecommendationList");
    const combined = [...items, ...(marketItems || []).map(item => item.message)];
    if (!combined.length) {
        Alfred.setHTML(target, `<li class="insight-item">Add what you hold to see this.</li>`);
        return;
    }

    Alfred.setHTML(target, combined.map(item => `<li class="insight-item">${Alfred.escapeHtml(item)}</li>`).join(""));
}

function renderInvestmentGrounding(grounding) {
    const evidenceTarget = document.getElementById("investmentGroundingEvidence");
    const notes = grounding.notes || [];
    const evidence = grounding.evidence || [];
    const evidenceItems = [
        ...notes.map(note => ({ note })),
        ...evidence.map(item => ({ proof: item })),
    ];
    Alfred.setHTML(evidenceTarget, evidenceItems.map(item => {
        if (item.note) {
            return `<li class="insight-item">${Alfred.escapeHtml(item.note)}</li>`;
        }
        const proof = item.proof || {};
        return `<li class="insight-item"><strong>${Alfred.escapeHtml(proof.source_name || proof.title || "Evidence")}</strong>: ${Alfred.escapeHtml(proof.summary || "")}${proof.source_url ? ` <a href="${Alfred.safeHref(proof.source_url)}" target="_blank" rel="noopener">Open the source</a>` : ""}</li>`;
    }).join(""));
}

const BEGINNER_ACTION = {hold: ["Hold", "badge text-bg-success"], review: ["Review", "badge text-bg-warning"], check: ["Check it", "badge text-bg-danger"], unknown: ["Not sure yet", "badge text-bg-secondary"]};

function renderBeginnerGuide(guide) {
    const picks = Array.isArray(guide.picks) ? guide.picks : [], holdings = Array.isArray(guide.holdings) ? guide.holdings : [];
    Alfred.setHTML(document.getElementById("beginnerPicks"), picks.length ? picks.map(pick => `
        <article class="metric-card">
            <p class="metric-kicker mb-1">${Alfred.escapeHtml(pick.kind || "Fund")} · ${Alfred.escapeHtml(pick.risk)} price swings</p>
            <h3 class="investment-watch-title mb-1">${Alfred.escapeHtml(pick.name)}</h3>
            <p class="metric-caption mb-2">${Alfred.escapeHtml(pick.fund_house || "")} · price ₹${Alfred.escapeHtml(pick.nav)} on ${Alfred.escapeHtml(pick.nav_date)}</p>
            <p class="mb-1">${Alfred.escapeHtml(pick.why)}</p>
            <p class="metric-caption mb-2">${Alfred.escapeHtml(pick.how)}</p>
            <button type="button" class="btn btn-outline-primary btn-sm" data-bought-code="${Alfred.escapeHtml(pick.scheme_code)}" data-bought-name="${Alfred.escapeHtml(pick.name)}">I bought this</button>
        </article>`).join("")
        : `<div class="empty-state">No picks right now. ${Alfred.escapeHtml(guide.picks_reason || "Today's official fund prices could not be checked. Try again later.")}</div>`);
    Alfred.setHTML(document.getElementById("beginnerHoldings"), holdings.length ? holdings.map(item => {
        const [label, chip] = BEGINNER_ACTION[item.action] || BEGINNER_ACTION.unknown;
        return `<li class="insight-item"><span class="${chip}">${label}</span> <strong>${Alfred.escapeHtml(item.name)}</strong>: ${Alfred.escapeHtml(item.text)}</li>`;
    }).join("") : `<li class="insight-item">None tracked yet. Add a fund with its name and units, or press "I bought this" on a pick.</li>`);
    document.getElementById("beginnerNote").textContent = guide.note || "";
}

// "I bought this" fills the Add Position form so the new holding gets its AMFI code and daily tracking.
document.addEventListener("click", event => {
    const button = event.target.closest("[data-bought-code]");
    if (!button) return;
    const name = button.dataset.boughtName;
    document.getElementById("investmentType").value = "mutual_fund";
    document.getElementById("investmentName").value = name.slice(0, 120);
    document.getElementById("investmentFund").value = name;
    document.getElementById("investmentFundCode").value = button.dataset.boughtCode;
    pickerMatches.Fund = [{scheme_code: button.dataset.boughtCode, name, nav: "", nav_date: ""}];
    const units = document.getElementById("investmentUnits");
    units.scrollIntoView({behavior: "smooth", block: "center"});
    units.focus();
    showInvestmentFeedback("Fund filled in. Enter the units you bought and the amount you paid, then save.", "info");
});

function renderInvestmentWatchlist(watchlist) {
    const modeTarget = document.getElementById("investmentWatchlistMode");
    const summaryTarget = document.getElementById("investmentWatchlistSummary");
    const cardsTarget = document.getElementById("investmentWatchlistCards");
    const algorithmTarget = document.getElementById("investmentWatchlistAlgorithm");
    const evidenceTarget = document.getElementById("investmentWatchlistEvidence");

    const regimeLabel = watchlist.regime?.label
        ? watchlist.regime.label.replaceAll("_", " ")
        : "unavailable";
    modeTarget.textContent = watchlist.available ? titleCase(regimeLabel) : "Not known yet";
    summaryTarget.textContent = watchlist.summary || "Waiting for market prices.";

    const items = Array.isArray(watchlist.items) ? watchlist.items : [];
    if (!items.length) {
        Alfred.setHTML(cardsTarget, `<div class="empty-state">No funds to watch right now.</div>`);
    } else {
        Alfred.setHTML(cardsTarget, items.map(item => {
            const score = clamp(item.short_horizon_score || 0, 0, 100);
            const proofChips = (item.proof || []).slice(0, 3).map(proof => `
                <a class="chip-neutral investment-proof-chip" href="${Alfred.escapeHtml(proof.source_url || "#")}" target="_blank" rel="noopener">
                    ${Alfred.escapeHtml(proof.label || "Proof")}
                </a>
            `).join("");
            const reasons = (item.why_it_ranked || []).slice(0, 3).map(reason => `
                <li>${Alfred.escapeHtml(reason)}</li>
            `).join("");
            return `
                <article class="metric-card investment-watch-card">
                    <div class="d-flex justify-content-between align-items-start gap-3 mb-2">
                        <div>
                            <p class="metric-kicker mb-1">${Alfred.escapeHtml(item.family_label || item.family || "Fund")}</p>
                            <h3 class="investment-watch-title mb-1">${Alfred.escapeHtml(item.scheme_name || "Mutual fund")}</h3>
                            <p class="metric-caption mb-0">${Alfred.escapeHtml(item.fund_house || "Fund house not known")}</p>
                            <p class="metric-caption mb-0">Price ${Alfred.escapeHtml(item.nav_source_value ?? String(item.nav ?? "unavailable"))} on ${Alfred.escapeHtml(item.nav_date || "unknown")}</p>
                            <p class="metric-caption mb-0">${Alfred.escapeHtml(String(item.observation_count ?? "Unknown"))} daily prices over ${Alfred.escapeHtml(String(item.history_days ?? "Unknown"))} days</p>
                        </div>
                        <div class="investment-watch-score">
                            <span>${Alfred.formatNumber(score, 1)} / 100</span>
                            <small>${Alfred.escapeHtml(item.outlook_label || "Watch")}</small>
                        </div>
                    </div>
                    <div class="investment-score-track mb-3">
                        <div class="investment-score-fill" style="width: ${score}%;"></div>
                    </div>
                    <div class="investment-watch-metrics">
                        ${renderWatchMetric("10 days", formatSignedPercent(item.return_10d_pct))}
                        ${renderWatchMetric("30 days", formatSignedPercent(item.return_30d_pct))}
                        ${renderWatchMetric("Price swings", item.realized_volatility_pct == null ? "Not known" : `${Alfred.formatNumber(item.realized_volatility_pct, 2)}%`)}
                        ${renderWatchMetric("Worst fall", formatSignedPercent(item.max_drawdown_pct))}
                    </div>
                    <ul class="investment-watch-notes mt-3">${reasons}</ul>
                    <div class="chip-row mt-3">${proofChips}</div>
                    <p class="metric-caption mt-3 mb-0">${Alfred.escapeHtml(item.caution || "")}</p>
                </article>
            `;
        }).join(""));
    }

    const algorithm = watchlist.algorithm || {};
    const factors = Array.isArray(algorithm.factors) ? algorithm.factors : [];
    Alfred.setHTML(algorithmTarget, `
        <div class="mini-card investment-algorithm-card">
            <div class="fw-semibold mb-2">${Alfred.escapeHtml(algorithm.name || "Transparent watchlist")}</div>
            <div class="muted small mb-2">Window: ${Alfred.formatNumber(algorithm.window_days || 0, 0)} days</div>
            <ul class="investment-watch-notes mb-3">
                ${factors.map(factor => `<li>${Alfred.escapeHtml(factor.label)} <span class="muted">(${Alfred.escapeHtml(factor.effect || "neutral")})</span></li>`).join("")}
            </ul>
            <p class="metric-caption mb-0">${Alfred.escapeHtml(algorithm.guardrail || "")}</p>
        </div>
    `);

    const evidenceItems = Array.isArray(watchlist.evidence) ? watchlist.evidence : [];
    Alfred.setHTML(evidenceTarget, evidenceItems.length
        ? evidenceItems.map(item => `
            <li class="insight-item">
                <strong>${Alfred.escapeHtml(item.source_name || item.title || "Evidence")}</strong>:
                ${Alfred.escapeHtml(item.summary || "")}
                ${item.source_url ? ` <a href="${Alfred.safeHref(item.source_url)}" target="_blank" rel="noopener">Open the source</a>` : ""}
            </li>
        `).join("")
        : `<li class="insight-item">No external proof items are available right now.</li>`);
}

function renderInvestmentPositions(items) {
    const body = document.getElementById("investmentPositionsBody");
    if (!items.length) {
        Alfred.setHTML(body, `<tr><td colspan="6" class="text-center muted py-4">Nothing added yet. Use the Add tab to enter a holding or a PDF.</td></tr>`);
        return;
    }

    Alfred.setHTML(body, items.map(item => `
        <tr data-currency="${Alfred.escapeHtml(item.currency || "")}">
            <td>
                <div class="fw-semibold">${Alfred.escapeHtml(item.asset_name)}</div>
                <div class="muted small">${Alfred.escapeHtml(["epf", "ppf", "nps"].includes(item.asset_type) ? item.asset_type.toUpperCase() : titleCase(item.asset_type.replaceAll("_", " ")))} ${item.institution ? ` · ${Alfred.escapeHtml(item.institution)}` : ""}${item.account_number ? ` …${Alfred.escapeHtml(item.account_number.slice(-4))}` : ""}${item.matures_on ? ` · matures ${Alfred.formatDate(item.matures_on)}` : ""}</div>
                ${item.currency === "INR" ? "" : `<div class="muted small" data-position-currency>${item.currency ? `In ${Alfred.escapeHtml(item.currency)}` : "Currency not recorded, shown in ₹"}</div>`}
                ${item.nav_state === "stale" ? `<div class="small text-danger" data-nav-state="stale">Value uses the ${item.coingecko_id ? "CoinGecko" : "AMFI"} price of ${Alfred.escapeHtml(item.nav_date)}. No newer price has arrived, so it may be out of date.</div>`
                    : item.nav_state === "waiting" ? `<div class="muted small" data-nav-state="waiting">Waiting for a fresh ${item.coingecko_id ? "CoinGecko" : "AMFI"} price. The value shown is the one you entered.</div>`
                    : item.nav_state === "current" ? `<div class="muted small" data-nav-state="current">Valued at the ${item.coingecko_id ? "CoinGecko" : "AMFI"} price of ${Alfred.escapeHtml(item.nav_date)}.</div>` : ""}
                ${["current", "stale"].includes(item.nav_state) ? "" : `<div class="muted small" data-value-date>${item.valued_on ? `Value as of ${Alfred.formatDate(item.valued_on)}` : "Date of this value: not recorded"}</div>`}
                ${item.units == null ? "" : `<div class="muted small">Units: ${Alfred.escapeHtml(item.units)}.${Number(item.monthly_sip) > 0 ? " Units your SIP bought since then are not counted until you enter the new total." : ""}</div>
                <details class="small"><summary>Update units</summary>
                    <form class="d-flex flex-wrap align-items-end gap-2 mt-1" data-units-form="${Number(item.id)}">
                        <label>Total units now<input class="form-control form-control-sm" name="units" type="number" min="0.00000001" step="0.00000001" value="${Alfred.escapeHtml(item.units)}" required></label>
                        <label>Total invested<input class="form-control form-control-sm" name="invested_amount" type="number" min="0" step="0.01" value="${Alfred.escapeHtml(item.invested_amount)}" required></label>
                        <button class="btn btn-sm btn-outline-primary" aria-label="Save units of ${Alfred.escapeHtml(item.asset_name)}">Save</button>
                        <p class="mb-0 w-100" role="status" data-units-status>Copy both from your latest statement.</p>
                    </form></details>`}
                <details class="small text-wrap" style="max-width:32rem" data-instalments="${Number(item.id)}"${openInstalments === Number(item.id) ? " open" : ""}><summary>Money in, money out and yearly return</summary>
                    <p class="mb-1" role="status" data-instalments-status>${yearlyReturnText(item)}</p>
                    <form class="d-flex flex-wrap align-items-end gap-2" data-instalments-form>
                        <label>Kind<select class="form-select form-select-sm" name="taken_out"><option value="">Money paid in</option><option value="true">Money taken out</option></select></label>
                        <label>Amount<input class="form-control form-control-sm" name="amount" type="number" min="0.01" step="0.01" value="${Number(item.monthly_sip) > 0 ? Alfred.escapeHtml(item.monthly_sip) : ""}" required></label>
                        <label hidden>What that part had cost you<input class="form-control form-control-sm" name="cost" type="number" min="0" step="0.01" aria-describedby="costHelp${Number(item.id)}" required disabled></label>
                        <label>Date<input class="form-control form-control-sm" name="paid_on" type="date" required></label>
                        <label>Every month until (optional)<input class="form-control form-control-sm" name="monthly_until" type="date"></label>
                        <button class="btn btn-sm btn-outline-primary" aria-label="Add money paid into or taken out of ${Alfred.escapeHtml(item.asset_name)}">Add</button>
                        <p class="mb-0 w-100" id="costHelp${Number(item.id)}" hidden>For a sale, copy what the sold part had cost from your statement. For a dividend or interest paid out to you, enter 0. Nothing here changes your invested amount, value, tax or net worth.</p>
                    </form>
                    <div data-instalments-list></div></details>
            </td>
            <td class="text-end">${Alfred.formatCurrency(item.invested_amount, item.currency)}</td>
            <td class="text-end">${Alfred.formatCurrency(item.current_value, item.currency)}</td>
            <td class="text-end ${Number(item.gain_loss) < 0 ? "text-danger" : "text-success"}">${Alfred.formatCurrency(item.gain_loss, item.currency)}${item.gain_loss_percent == null ? "" : `<div class="small">${Alfred.changeChip(item.gain_loss_percent, {gain: true})}</div>`}${item.yearly_return?.percent == null ? "" : `<div class="muted small" data-yearly-return>${Alfred.escapeHtml(item.yearly_return.percent)}% a year</div>`}</td>
            <td class="text-end">${Alfred.formatCurrency(item.monthly_sip, item.currency)}</td>
            <td>${Alfred.escapeHtml(item.risk_level || "Not set")}</td>
        </tr>
    `).join(""));
    if (openInstalments) listInstalments(document.querySelector(`[data-instalments="${openInstalments}"]`));
}

let openInstalments = null;  // stays open when the table is drawn again

function yearlyReturnText(item) {
    const paid = item.yearly_return?.ppf_this_year;
    return yearlyReturnState(item) + (paid == null ? "" : ` PPF: ${Alfred.escapeHtml(Alfred.formatCurrency(paid, item.currency))} entered since 1 April. The scheme takes up to ₹1,50,000 a financial year from you, for all your PPF accounts together.`);
}

function yearlyReturnState(item) {
    const found = item.yearly_return || {}, money = value => Alfred.escapeHtml(Alfred.formatCurrency(Math.abs(value), item.currency));
    return {
        none: "Add the dates and amounts you paid in or took out to see what this earned per year.",
        early: "On one of these dates more was taken out than had been paid in by then. Add the missing payments or correct the dates.",
        incomplete: `${found.taken_out ? `What you paid in, less what the parts taken out had cost, comes to ${money(found.total)}` : `These ${Number(found.count)} payments add up to ${money(found.total)}`}, ${money(found.missing)} ${found.missing > 0 ? "less" : "more"} than the invested amount. The yearly return appears once they match.${found.missing < 0 ? " If you sold a part, add it as money taken out." : ""}`,
        undated: "The date of this value is not recorded, so a yearly return cannot be worked out.",
        newer: "The latest entry is newer than this value. The yearly return appears once the value is updated.",
        short: "The first payment is less than a year old, so a yearly return would mislead.",
        unavailable: "There is no single yearly return for these dates and amounts, so none is shown. Check the entries and the value.",
        ready: `Earned ${Alfred.escapeHtml(found.percent)}% a year up to ${Alfred.formatDate(item.valued_on)}, counting the date of every payment and withdrawal. Right only if every sale, dividend and interest paid out to you is in the list. It says nothing about future returns.`,
    }[found.state] || "";
}

function listInstalments(box) {
    if (!box) return;
    Alfred.fetchJSON(`/api/investments/${box.dataset.instalments}/instalments/`).then(({ instalments }) => {
        const money = value => Alfred.escapeHtml(Alfred.formatCurrency(value, box.closest("tr").dataset.currency || undefined));
        Alfred.setHTML(box.querySelector("[data-instalments-list]"), !instalments.length ? "" : `
            <ul class="list-unstyled my-2 overflow-auto" style="max-height:12rem" tabindex="0" aria-label="Money paid in and taken out">${instalments.map(row => `
                <li>${Alfred.formatDate(row.paid_on)}: ${row.cost == null ? `${money(row.amount)} paid in` : `${money(-row.amount)} taken out, had cost ${money(row.cost)}`} <button type="button" class="btn btn-sm btn-link" data-instalment-remove="${Number(row.id)}" aria-label="Remove ${money(Math.abs(row.amount))} ${row.cost == null ? "paid in" : "taken out"} on ${Alfred.formatDate(row.paid_on)}">Remove</button></li>`).join("")}</ul>
            <button type="button" class="btn btn-sm btn-outline-secondary" data-instalment-remove="">Remove all</button>`);
    }).catch(error => { box.querySelector("[data-instalments-status]").textContent = error.message; });
}

document.addEventListener("toggle", event => {
    const box = event.target.closest?.("[data-instalments]");
    if (!box || !box.isConnected) return;
    if (box.open) { openInstalments = Number(box.dataset.instalments); listInstalments(box); }
    else if (openInstalments === Number(box.dataset.instalments)) openInstalments = null;
}, true);

function changeInstalments(box, button, path, options) {
    button.disabled = true;
    Alfred.fetchJSON(`/api/investments/${box.dataset.instalments}/instalments/${path}`, options)
        .then(result => {
            if (result?.added === 0) throw new Error("That is already in the list. If you paid the same amount twice that day, save one payment for both together.");
            return loadInvestmentDashboard();
        })
        .catch(error => { box.querySelector("[data-instalments-status]").textContent = error.message; button.disabled = false; });
}

document.addEventListener("click", event => {
    const button = event.target.closest("[data-instalment-remove]");
    if (!button) return;
    const id = button.dataset.instalmentRemove;
    if (!id && !window.confirm("Remove every payment and withdrawal listed for this holding? Its invested amount, units and value stay as they are.")) return;
    changeInstalments(button.closest("[data-instalments]"), button, id ? `${id}/` : "", { method: "DELETE" });
});

document.addEventListener("change", event => {
    const form = event.target.closest("[data-instalments-form]");
    if (!form || event.target.name !== "taken_out") return;
    const out = Boolean(event.target.value);
    form.cost.disabled = form.cost.closest("label").hidden = form.querySelector("p").hidden = !out;
    if (out) form.amount.value = "";  // the monthly amount filled in is for payments
});

document.addEventListener("submit", event => {
    const form = event.target.closest("[data-instalments-form]");
    if (!form) return;
    event.preventDefault();
    const values = Object.fromEntries([...new FormData(form)].filter(([, value]) => value));
    changeInstalments(form.closest("[data-instalments]"), form.querySelector("button"), "", { method: "POST", body: JSON.stringify(values) });
});

document.addEventListener("submit", event => {
    const form = event.target.closest("[data-units-form]");
    if (!form) return;
    event.preventDefault();
    const save = form.querySelector("button");
    save.disabled = true;
    Alfred.fetchJSON(`/api/investments/${form.dataset.unitsForm}/`, { method: "PATCH", body: JSON.stringify(Object.fromEntries(new FormData(form))) })
        .then(() => loadInvestmentDashboard())
        .catch(error => { form.querySelector("[data-units-status]").textContent = error.message; save.disabled = false; });
});

function renderInvestmentImports(items) {
    const target = document.getElementById("investmentImportList");
    if (!target) {
        return;
    }
    if (!Array.isArray(items) || !items.length) {
        Alfred.setHTML(target, `<div class="empty-state">No portfolio imports tracked yet.</div>`);
        return;
    }

    Alfred.setHTML(target, items.slice(0, 8).map(item => {
        const linkedCount = Array.isArray(item.linked_investments) ? item.linked_investments.length : 0;
        const parserLabel = item.parser_status_label || item.parser_status || "Unknown";
        return `
            <div class="data-row align-items-start">
                <div class="data-label">
                    <div class="fw-semibold">${Alfred.escapeHtml(item.file_name || "Portfolio PDF")}</div>
                    <div class="muted small">${Alfred.formatDateTime(item.created_at)}</div>
                </div>
                <div class="data-value">
                    <div class="fw-semibold">${Alfred.escapeHtml(item.broker_name || "Portfolio import")}</div>
                    <div class="muted small">${Alfred.escapeHtml(parserLabel)}${item.review_state === "confirmed" ? "" : " | Read automatically, so check it against the PDF"}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.summary || `${linkedCount} holdings linked`)}</div>
                    ${item.review_state ? `<a class="btn btn-sm btn-outline-primary mt-2" href="/investments/import-uploads/${Number(item.id)}/review/">${item.review_state === "confirmed" ? "View confirmed review" : "Review extracted holdings"}</a>` : ""}
                    ${item.extracted_payload?.layout_review ? `<div class="muted small">Source extraction: ${Alfred.escapeHtml(item.extracted_payload.layout_review.reason || "Review the source table.")}${item.extracted_payload.review_queue_resolved ? " Owner corrections applied; source extraction is unchanged." : ""}</div>` : ""}
                </div>
            </div>
        `;
    }).join(""));
}

function submitInvestmentForm(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    ["invested_amount", "monthly_sip", "current_value", "annual_return_rate"].forEach(key => {
        payload[key] = Number(payload[key] || 0);
    });
    if (!payload.value_date) delete payload.value_date;  // empty means today
    if (!payload.matures_on) delete payload.matures_on;
    if (!payload.units) delete payload.units;  // units are a decimal string; empty means not recorded

    Alfred.whileSending(form, Alfred.fetchJSON("/api/investments/", {
        method: "POST",
        body: JSON.stringify(payload),
    }))
        .then(() => {
            form.reset();
            ["investmentFundCode", "investmentCoinCode"].forEach(id => { document.getElementById(id).value = ""; });  // reset() keeps hidden fields
            showInvestmentFeedback("Position saved.", "success");
            loadInvestmentDashboard();
        })
        .catch(error => showInvestmentFeedback(error.message, "danger"));
}

// Name pickers: a fund is looked up in AMFI's list and a coin in CoinGecko's; picking one stores its code for revaluation.
const pickerMatches = {};
function setupPicker(prefix, url, field, describe) {
    const input = document.getElementById(`investment${prefix}`), list = document.getElementById(`investment${prefix}List`), code = document.getElementById(`investment${prefix}Code`);
    if (!input) return;
    let timer = null;
    pickerMatches[prefix] = [];
    input.addEventListener("input", () => {
        const picked = pickerMatches[prefix].find(match => describe(match).value === input.value);
        code.value = picked ? picked[field] : "";
        if (picked) {
            const name = document.getElementById("investmentName") || document.querySelector('[name="asset_name"]');
            if (name && !name.value) name.value = picked.name.slice(0, 120);
            return;
        }
        clearTimeout(timer);
        if (input.value.trim().length < 3) return;
        timer = setTimeout(async () => {
            try {
                pickerMatches[prefix] = Object.values(await Alfred.fetchJSON(`${url}?q=${encodeURIComponent(input.value.trim())}`))[0] || [];
                list.replaceChildren(...pickerMatches[prefix].map(match => Object.assign(document.createElement("option"), describe(match))));
            } catch (error) { pickerMatches[prefix] = []; }
        }, 300);
    });
}
document.addEventListener("DOMContentLoaded", () => {
    setupPicker("Fund", "/api/investments/funds/", "scheme_code", fund => ({value: fund.name, label: `NAV ₹${fund.nav} on ${fund.nav_date}`}));
    setupPicker("Coin", "/api/investments/coins/", "id", coin => ({value: `${coin.name} (${coin.symbol})`, label: coin.id}));
});

function showInvestmentFeedback(message, tone) {
    const box = document.getElementById("investmentFormFeedback");
    box.className = `alert alert-${tone} mb-0`;
    box.textContent = message;
    box.classList.remove("d-none");
}

async function uploadInvestmentPdfs() {
    const input = document.getElementById("investmentPdfFiles");
    const button = document.getElementById("uploadInvestmentPdfBtn");
    const files = Array.from(input?.files || []);
    if (!files.length) {
        showInvestmentImportStatus("Choose at least one portfolio PDF first.", "warning");
        return;
    }

    Alfred.lockLiveRefresh(document.getElementById("investmentRoot"), 8000);
    Alfred.setDisabledIfChanged(button, true);
    Alfred.showUploadProgress("investmentImportStatus", {
        phase: "preparing",
        current: 1,
        total: files.length,
        percent: 0,
    });

    try {
        const results = await Alfred.uploadFilesSequentially(
            files,
            (file, helpers) => {
                const payload = new FormData();
                payload.append("file", file);
                return Alfred.uploadJSON("/api/investments/import-pdf/", {
                    body: payload,
                    onUploadState: state => helpers.reportProgress(state),
                });
            },
            {
                onProgress: state => Alfred.showUploadProgress("investmentImportStatus", state),
            },
        );
        const summary = Alfred.summarizeUploadBatch(results, {
            itemLabel: "portfolio document",
            successVerb: "processed",
        });
        const successfulMessages = summary.succeeded
            .map(item => item.data?.message)
            .filter(Boolean);
        showInvestmentImportStatus(successfulMessages[0] || summary.message, summary.tone);
        if (input) {
            input.value = "";
        }
        loadInvestmentDashboard();
    } catch (error) {
        showInvestmentImportStatus(error.message || "Could not upload the portfolio PDFs.", "danger");
    } finally {
        Alfred.setDisabledIfChanged(button, false);
    }
}

function showInvestmentImportStatus(message, tone) {
    const target = document.getElementById("investmentImportStatus");
    if (!target) {
        return;
    }
    target.className = `alert alert-${tone} mb-0`;
    target.textContent = message;
}

function renderWatchMetric(label, value) {
    return `
        <div class="mini-card investment-watch-metric">
            <span>${Alfred.escapeHtml(label)}</span>
            <strong>${Alfred.escapeHtml(value)}</strong>
        </div>
    `;
}

function clamp(value, min, max) {
    return Math.max(min, Math.min(max, Number(value || 0)));
}

function formatSignedPercent(value) {
    if (value == null) return "Not known";
    const number = Number(value || 0);
    return `${number >= 0 ? "+" : ""}${Alfred.formatNumber(number, 2)}%`;
}

function titleCase(value) {
    return String(value || "")
        .split(" ")
        .filter(Boolean)
        .map(token => token.charAt(0).toUpperCase() + token.slice(1))
        .join(" ");
}

const RESEARCH_RATING = { buy: "Buy", overweight: "Own more", hold: "Hold", underweight: "Own less", sell: "Sell" };
const researchToday = () => new Date().toLocaleDateString("en-CA");
const researchInThreeMonths = () => { const d = new Date(); d.setMonth(d.getMonth() + 3); return d.toLocaleDateString("en-CA"); };

function resetResearchDates(form) {
    form.elements.decided_on.value = researchToday();
    form.elements.review_on.value = researchInThreeMonths();
}

function initResearchJournal() {
    const form = document.getElementById("researchDecisionForm");
    if (!form) return;
    resetResearchDates(form);
    form.addEventListener("submit", submitResearchDecision);
    form.elements.instrument.addEventListener("change", () => loadResearchLessons(form.elements.instrument.value));
    loadResearchDecisions();
    document.addEventListener("research:changed", loadResearchDecisions);  // the research desk saved an accepted call
    document.getElementById("researchPacketForm")?.addEventListener("submit", loadResearchPacket);
}

function fillPacketHoldings(items) {
    const select = document.getElementById("researchPacketHolding");
    if (!select) return;
    const chosen = select.value;
    select.replaceChildren(new Option("No / not listed", ""), ...items.map(item => new Option(item.asset_name, String(item.id))));
    select.value = items.some(item => String(item.id) === chosen) ? chosen : "";
}

let researchLookupEpoch=0, researchLookupController;
async function loadResearchPacket(event) {
    event.preventDefault();
    const ticket=++researchLookupEpoch; researchLookupController?.abort(); researchLookupController=new AbortController();
    const form = event.currentTarget, target = document.getElementById("researchPacket");
    const query = new URLSearchParams({ symbol: form.elements.symbol.value.trim() });
    if (form.elements.holding.value) query.set("holding", form.elements.holding.value);
    target.innerHTML = `<p class="muted small mb-0">Fetching dated public data…</p>`;
    try {
        query.set("refresh", "1");
        const packet = await Alfred.fetchJSON(`/api/investments/research/packet/?${query}`,{signal:researchLookupController.signal});
        if(ticket!==researchLookupEpoch)return;
        window.ResearchSearches?.refresh();
        target.innerHTML = researchPacketHtml(packet);
        ShareCharts.show(document.getElementById("researchShare"), packet.symbol);
        prefillResearchView(packet);
        document.getElementById("researchChallengeButton").addEventListener("click", () =>
            loadResearchChallenge(Object.fromEntries(query), document.getElementById("researchChallengeRole").value));
        document.getElementById("researchPersonalButton").addEventListener("click", () => loadResearchPersonalChallenge(Object.fromEntries(query)));
    } catch (error) {
        if(ticket!==researchLookupEpoch || error.name==="AbortError")return;
        const e = Alfred.escapeHtml, matches = error.code === "choose_symbol" ? error.payload?.matches || [] : [];
        target.innerHTML = `<div class="alert alert-warning mb-0" role="alert">${e(error.message || "The packet could not be built.")}
            ${matches.length ? `<div class="d-flex flex-wrap gap-2 mt-2" id="researchSymbolMatches">${matches.map(m =>
                `<button type="button" class="btn btn-outline-secondary btn-sm" data-symbol="${e(m.symbol)}">${e(m.name || m.symbol)} · ${e(m.exchange)} (${e(m.symbol)})</button>`).join("")}</div>` : ""}</div>`;
        target.querySelectorAll("[data-symbol]").forEach(button => button.addEventListener("click", () => {
            form.elements.symbol.value = button.dataset.symbol;
            form.requestSubmit();
        }));
    }
}

function researchPacketHtml(p) {
    const e = Alfred.escapeHtml;
    const points = (title, items, id) => `<div class="col-md-6" id="${id}"><p class="fw-semibold mb-1">${title}</p>${items.length
        ? `<ul class="mb-0">${items.map(item => `<li>${e(item.point)} <span class="muted small">(${e(item.as_of)})</span></li>`).join("")}</ul>`
        : `<p class="muted small mb-0">None found.</p>`}</div>`;
    const list = items => `<ul class="mb-0">${items.map(item => `<li>${e(item)}</li>`).join("")}</ul>`;
    const v = p.valuation || {};
    const valuation = v.status === "estimated"
        ? `Price-to-earnings ${e(String(v.price_to_earnings))} (earnings yield ${e(String(v.earnings_yield_pct))}%) as of ${e(v.as_of)}. ${e(v.basis)} ${e(v.uncertainty)}`
        : `Unavailable: ${e(v.reason || "")}`;
    const b = p.beginner || {};
    return `<div class="mini-card" id="researchPacketResult">
        <p class="small">${e(p.freshness?.note || "Source freshness unavailable.")} Price evidence: ${e(p.freshness?.price_status || "unknown")} · ${e(p.freshness?.price_as_of || "no dated quote")}.</p>
        ${b.label ? `<div class="border-bottom pb-2 mb-2" id="researchBeginner">
            <p class="fw-semibold mb-1">In plain words: <span class="badge text-bg-${{ positive: "success", caution: "danger", mixed: "warning" }[b.lean] || "secondary"}">${e(b.label)}</span></p>
            <p class="mb-1">${e(b.headline)} (${e(String(b.good_signs))} good, ${e(String(b.warning_signs))} warning)</p>
            ${list(b.steps || [])}<p class="muted small mt-1 mb-0">${e(b.note)}</p></div>` : ""}
        <div id="researchShare" class="border-bottom pb-3 mb-3"></div>
        <p class="metric-kicker mb-1">${e(p.symbol)} · statements to ${e(p.latest_period_end || "unknown")} · retrieved ${e((p.retrieved_at || "").slice(0, 10))}
            · <a href="${Alfred.safeHref(p.source_url)}" target="_blank" rel="noopener">Source</a></p>
        <div class="row g-3">${points("Good signs", p.bullish || [], "researchPacketBull")}${points("Warning signs", p.bearish || [], "researchPacketBear")}</div>
        <p class="mt-3 mb-1"><strong>Is the price high?</strong> <span id="researchPacketValuation">${valuation}</span></p>
        <p class="mb-1"><strong>Your money in it:</strong> ${e(p.portfolio?.detail || "")}</p>
        ${(p.thesis_changes || []).length ? `<p class="fw-semibold mt-2 mb-1">What to watch for</p>${list(p.thesis_changes)}` : ""}
        <p class="fw-semibold mt-2 mb-1">Not checked here</p>${list(p.missing_evidence || [])}
        <p class="fw-semibold mt-2 mb-1">What you can do</p>${list(p.options || [])}
        <p class="muted small mt-2 mb-0">${(p.limits || []).map(e).join(" ")}</p>
        <div class="d-flex flex-wrap gap-2 align-items-end mt-3">
            <div><label for="researchChallengeRole" class="form-label small mb-1">Second opinion from</label>
            <select id="researchChallengeRole" class="form-select form-select-sm">
                <option value="team" selected>The whole research team: for, against and risks</option>
                <option value="sceptic">Sceptic: reasons to doubt</option>
                <option value="advocate">Advocate: the case for</option>
                <option value="risk_manager">Risk manager: what could go wrong</option>
            </select></div>
            <button type="button" class="btn btn-outline-secondary btn-sm" id="researchChallengeButton">Ask the research team (local AI)</button>
        </div>
        <div id="researchChallenge" class="mt-2" aria-live="polite"></div>
        <div class="border-top mt-3 pt-2" id="researchPersonal">
            <p class="fw-semibold mb-1">Challenge your own view</p>
            <p class="muted small mb-1">The second opinion above sees only public data. This check also reads your saved view of this stock and your holding's share, on your local AI only.</p>
            <div class="form-check"><input class="form-check-input" type="checkbox" id="researchPersonalConsent">
                <label class="form-check-label small" for="researchPersonalConsent">Use my holding's share and my saved views of this stock for this check. They stay on this computer.</label></div>
            <button type="button" class="btn btn-outline-secondary btn-sm mt-2" id="researchPersonalButton">Challenge my own view (local AI)</button>
            <div id="researchPersonalResult" class="mt-2" aria-live="polite"></div>
        </div>
    </div>`;
}

async function loadResearchPersonalChallenge(params) {
    const target = document.getElementById("researchPersonalResult"), button = document.getElementById("researchPersonalButton");
    const e = Alfred.escapeHtml;
    button.disabled = true;
    target.innerHTML = `<p class="muted small mb-0">Your local AI is checking your view; on this PC it can take up to two minutes…</p>`;
    try {
        const body = { ...params, include_personal: document.getElementById("researchPersonalConsent").checked };
        const c = await Alfred.fetchJSON("/api/investments/research/packet/personal-challenge/", { method: "POST", body: JSON.stringify(body) });
        if (c.status !== "challenged") { target.innerHTML = `<p class="muted small mb-0">${e(c.detail || "")}</p>`; return; }
        target.innerHTML = `<div id="researchPersonalChallenge"><p class="small mb-1">Used: ${c.context_used.map(e).join("; ")}.</p>
            ${c.objections.length ? `<ul class="mb-2">${c.objections.map(o => `<li><span class="muted">${e(o.point)}</span> — ${e(o.objection)}</li>`).join("")}</ul>` : ""}
            ${c.overlooked.length ? `<p class="fw-semibold mb-1">Personal risks to check</p><ul class="mb-2">${c.overlooked.map(item => `<li>${e(item)}</li>`).join("")}</ul>` : ""}
            <p class="muted small mb-0">${c.dropped ? `${e(String(c.dropped))} reply item(s) were dropped. ` : ""}${c.limits.map(e).join(" ")}</p></div>`;
    } catch (error) {
        target.innerHTML = `<div class="alert alert-warning mb-0" role="alert">${e(error.message || "The check failed.")}</div>`;
    } finally {
        button.disabled = false;
    }
}

function prefillResearchView(packet) {
    const form = document.getElementById("researchDecisionForm");
    if (!form || form.elements.instrument.value.trim()) return;
    form.elements.instrument.value = packet.symbol;
    const price = packet.metrics?.price;
    if (price && !form.elements.entry_price.value) form.elements.entry_price.value = price.last_close;
    if ([...form.elements.currency.options].some(option => option.value && option.value === packet.price_currency)) form.elements.currency.value = packet.price_currency;
    loadResearchLessons(packet.symbol);
}

// The research team: the advocate (bull), the sceptic (bear) and the risk manager each review the public packet in turn.
async function loadResearchChallenge(params, choice) {
    const target = document.getElementById("researchChallenge"), button = document.getElementById("researchChallengeButton");
    const e = Alfred.escapeHtml, roles = choice === "team" ? ["advocate", "sceptic", "risk_manager"] : [choice];
    const done = [];
    const render = waiting => `<div id="researchChallengeResult">${done.join("")}</div>${waiting
        ? `<p class="muted small mb-0">Your local AI is reviewing this packet (${done.length + 1} of ${roles.length}); on this PC each view can take a few minutes…</p>` : ""}`;
    button.disabled = true;
    target.innerHTML = render(true);
    try {
        for (const role of roles) {
            const c = await Alfred.fetchJSON("/api/investments/research/packet/challenge/", { method: "POST", body: JSON.stringify({ ...params, role }) });
            done.push(c.status !== "challenged" ? `<p class="muted small mb-2">${e(c.detail || "")}</p>` : `<div class="mb-2" data-research-role="${e(role)}">
                <p class="fw-semibold mb-1">${e(c.role_label)} (${e(c.model)})</p>
                ${c.objections.length ? `<ul class="mb-1">${c.objections.map(o => `<li><span class="muted">${e(o.point)}</span> — ${e(o.objection)}</li>`).join("")}</ul>` : ""}
                ${c.overlooked.length ? `<p class="small fw-semibold mb-1">Not covered by the packet</p><ul class="mb-1">${c.overlooked.map(item => `<li>${e(item)}</li>`).join("")}</ul>` : ""}
                <p class="muted small mb-0">${c.dropped ? `${e(String(c.dropped))} reply item(s) were dropped for citing no packet point or stating a number. ` : ""}${c.limits.map(e).join(" ")}</p></div>`);
            target.innerHTML = render(done.length < roles.length);
            if (c.status !== "challenged") break;
        }
    } catch (error) {
        target.innerHTML = `${render(false)}<div class="alert alert-warning mb-0" role="alert">${e(error.message || "The challenge failed.")}</div>`;
    } finally {
        button.disabled = false;
    }
}

function researchPercent(value) {
    return value == null ? "unavailable" : `${Number(value) > 0 ? "+" : ""}${value}%`;
}

function researchOutcomeText(item) {
    const o = item.outcome || {};
    if (o.status !== "settled") return `Waiting until ${o.review_on}, then enter the price to see if you were right.`;
    const versus = o.alpha_percent != null
        ? ` ${item.benchmark} moved ${researchPercent(o.benchmark_return_percent)}, so you did ${researchPercent(o.alpha_percent)} against the market.`
        : "";
    const verdict = { supported: "You were right.", not_supported: "You were wrong this time.", not_judged: "Hold has no direction to judge." }[o.direction] || "";
    return `Checked ${item.settled_on}: the price moved ${researchPercent(o.return_percent)}.${versus} ${verdict}`;
}

function loadResearchLessons(instrument) {
    const target = document.getElementById("researchLessons");
    if (!instrument.trim()) { target.replaceChildren(); return; }
    Alfred.fetchJSON(`/api/investments/research/lessons/?instrument=${encodeURIComponent(instrument.trim())}`).then(data => {
        const row = item => `<li><strong>${Alfred.escapeHtml(item.instrument)}</strong> · ${Alfred.escapeHtml(RESEARCH_RATING[item.rating] || item.rating)} on ${Alfred.escapeHtml(item.decided_on)}: ${Alfred.escapeHtml(item.lesson)}</li>`;
        const parts = [];
        if (data.same_instrument.length) parts.push(`<p class="mb-1 fw-semibold">What you learned about this one before</p><ul class="mb-2">${data.same_instrument.map(row).join("")}</ul>`);
        if (data.other_instruments.length) parts.push(`<p class="mb-1 fw-semibold">Lessons from your other views</p><ul class="mb-0">${data.other_instruments.map(row).join("")}</ul>`);
        target.innerHTML = parts.length ? `<div class="mini-card" id="researchLessonsPanel">${parts.join("")}</div>` : "";
    }).catch(() => target.replaceChildren());
}

function researchDecisionCard(item, today) {
    const canSettle = item.outcome?.status === "pending" && item.review_on <= today;
    const settled = item.outcome?.status === "settled";
    const lessonField = `<div class="flex-grow-1"><label class="form-label small mb-1" for="researchLesson${item.id}">What did you learn?</label>
        <input class="form-control form-control-sm" id="researchLesson${item.id}" maxlength="2000" value="${Alfred.escapeHtml(item.lesson || "")}"></div>`;
    const settle = canSettle ? `
        <div class="d-flex flex-wrap gap-2 align-items-end mt-2">
            <div><label class="form-label small mb-1" for="researchExit${item.id}">Price now</label>
                <input class="form-control form-control-sm" id="researchExit${item.id}" type="number" min="0.0001" step="0.0001"></div>
            ${item.benchmark_entry != null ? `<div><label class="form-label small mb-1" for="researchBenchExit${item.id}">${Alfred.escapeHtml(item.benchmark)} level now</label>
                <input class="form-control form-control-sm" id="researchBenchExit${item.id}" type="number" min="0.0001" step="0.0001"></div>` : ""}
            ${lessonField}
            <button type="button" class="btn btn-outline-primary btn-sm" data-research-settle="${item.id}">See if I was right</button>
        </div>` : settled ? `
        <div class="d-flex flex-wrap gap-2 align-items-end mt-2">
            ${lessonField}
            <button type="button" class="btn btn-outline-secondary btn-sm" data-research-lesson="${item.id}">Save lesson</button>
        </div>` : "";
    return `
        <div class="mini-card" data-research-id="${item.id}">
            <div class="d-flex justify-content-between flex-wrap gap-2">
                <strong>${Alfred.escapeHtml(item.instrument)} · ${Alfred.escapeHtml(RESEARCH_RATING[item.rating] || item.rating)}</strong>
                <span class="muted small">${Alfred.escapeHtml(item.decided_on)} at ${Alfred.escapeHtml(item.entry_price)}${item.currency ? ` ${Alfred.escapeHtml(item.currency)}` : ""}</span>
            </div>
            <p class="small mb-1">${Alfred.escapeHtml(item.thesis)}</p>
            <p class="small mb-1" id="researchOutcome${item.id}">${Alfred.escapeHtml(researchOutcomeText(item))}</p>
            ${settle}
            <button type="button" class="btn btn-link btn-sm text-danger px-0" data-research-delete="${item.id}" aria-label="Delete research decision on ${Alfred.escapeHtml(item.instrument)}">Delete</button>
        </div>`;
}

function researchHistoryCard(row) {
    const e = Alfred.escapeHtml, rating = value => e(RESEARCH_RATING[value] || value);
    const current = row.versions[0];
    const state = {
        review_due: `Your view is past its check date (${e(current.review_on)}). Check it below or save a new view.`,
        current: `Next check on ${e(current.review_on)}.`,
        checked: "Your latest view has been checked.",
    }[row.freshness];
    const version = item => `<li class="mb-2"><strong>Version ${item.version}, ${e(item.decided_on)}: ${rating(item.rating)}</strong>${
        item.previous_rating && item.previous_rating !== item.rating ? ` (was ${rating(item.previous_rating)})` : ""}
        ${item.replaced_on ? `<span class="muted">· replaced on ${e(item.replaced_on)}${item.replaced_unchecked ? ", before you checked it" : ""}</span>` : `<span class="muted">· current</span>`}
        <div>${e(item.thesis)}</div></li>`;
    return `<div class="mini-card" data-research-history="${e(row.key)}">
        <div class="d-flex justify-content-between flex-wrap gap-2">
            <strong>${e(row.instrument)} · ${rating(current.rating)}</strong>
            <span class="small">${row.held ? "You own this" : "Watching only"} · ${row.versions.length} view${row.versions.length === 1 ? "" : "s"}</span>
        </div>
        <p class="small mb-1${row.freshness === "review_due" ? " fw-semibold" : ""}">${state}</p>
        ${row.versions.length > 1 ? `<details class="small"><summary>How your view changed</summary><ol class="list-unstyled mt-2 mb-0">${row.versions.map(version).join("")}</ol></details>` : ""}
    </div>`;
}

function loadResearchHistory() {
    const target = document.getElementById("researchHistory");
    return Alfred.fetchJSON("/api/investments/research/history/").then(data => {
        target.innerHTML = data.instruments.length ? data.instruments.map(researchHistoryCard).join("")
            : "";
    }).catch(() => { target.innerHTML = `<p class="small mb-0">Your view history could not load. Reload the page to retry; nothing was changed.</p>`; });
}

function loadResearchDecisions() {
    loadResearchHistory();
    return Alfred.fetchJSON("/api/investments/research/").then(data => {
        const items = Array.isArray(data) ? data : (data.results || []);
        const target = document.getElementById("researchDecisionList");
        if (!items.length) { target.innerHTML = `<div class="empty-state">No views saved yet. Look up a stock, or write down your own view.</div>`; return; }
        const today = researchToday();
        target.innerHTML = items.map(item => researchDecisionCard(item, today)).join("");
        target.querySelectorAll("[data-research-settle]").forEach(button => button.addEventListener("click", () => settleResearchDecision(button.dataset.researchSettle)));
        target.querySelectorAll("[data-research-lesson]").forEach(button => button.addEventListener("click", () => settleResearchDecision(button.dataset.researchLesson, true)));
        target.querySelectorAll("[data-research-delete]").forEach(button => button.addEventListener("click", () => deleteResearchDecision(button.dataset.researchDelete)));
    }).catch(error => showResearchFeedback(error.message, "danger"));
}

function showResearchFeedback(message, tone) {
    const box = document.getElementById("researchFeedback");
    box.className = `alert alert-${tone} mb-0`;
    box.textContent = message;
}

function submitResearchDecision(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("button[type=submit]");
    const payload = Object.fromEntries(new FormData(form).entries());
    if (!payload.benchmark_entry) delete payload.benchmark_entry;
    button.disabled = true;
    Alfred.fetchJSON("/api/investments/research/", { method: "POST", body: JSON.stringify(payload) })
        .then(() => {
            form.reset();
            resetResearchDates(form);
            document.getElementById("researchLessons").replaceChildren();
            showResearchFeedback(`View saved. Come back on ${payload.review_on} to see if you were right.`, "success");
            return loadResearchDecisions();
        })
        .catch(error => showResearchFeedback(error.message, "danger"))
        .finally(() => { button.disabled = false; });
}

function settleResearchDecision(id, lessonOnly = false) {
    const payload = { lesson: document.getElementById(`researchLesson${id}`).value };
    if (!lessonOnly) {
        payload.exit_price = document.getElementById(`researchExit${id}`).value;
        const bench = document.getElementById(`researchBenchExit${id}`);
        if (bench) payload.benchmark_exit = bench.value;
    }
    Alfred.fetchJSON(`/api/investments/research/${id}/settle/`, { method: "POST", body: JSON.stringify(payload) })
        .then(() => { showResearchFeedback(lessonOnly ? "Lesson saved." : "Checked. Your result is below.", "success"); return loadResearchDecisions(); })
        .catch(error => showResearchFeedback(error.message, "danger"));
}

function deleteResearchDecision(id) {
    if (!window.confirm("Delete this view? Your holdings are not affected.")) return;
    Alfred.fetchJSON(`/api/investments/research/${id}/`, { method: "DELETE" })
        .then(() => { showResearchFeedback("View deleted.", "success"); return loadResearchDecisions(); })
        .catch(error => showResearchFeedback(error.message, "danger"));
}

// WEALTH2-001: the owner uploads each fund's monthly portfolio file; the server keeps its parsed rows only when Save is ticked.
let lookThroughHoldings = [], lookThroughCount = 0;

function initLookThrough() {
    const form = document.getElementById("lookThroughForm");
    if (!form) return;
    addLookThroughRow();
    document.getElementById("lookThroughAdd").addEventListener("click", () => {
        addLookThroughRow();
        document.querySelector("#lookThroughRows fieldset:last-child select")?.focus();
    });
    form.addEventListener("submit", submitLookThrough);
    document.getElementById("lookThroughSavedForm").addEventListener("submit", submitSavedLookThrough);
    loadSavedPortfolios();
}

function loadSavedPortfolios() {
    return Alfred.fetchJSON("/api/investments/look-through/saved/").then(rows => {
        const latest = new Map();
        rows.forEach(row => { if (!latest.has(row.investment_id)) latest.set(row.investment_id, row); });  // newest first from the server
        const esc = Alfred.escapeHtml, list = document.getElementById("lookThroughSaved");
        Alfred.setHTML(list, [...latest.values()].map(row => `<li class="d-flex flex-wrap align-items-center gap-2 mb-1">
            <input class="form-check-input mt-0" type="checkbox" id="lookThroughSaved${row.id}" value="${row.investment_id}">
            <label class="form-check-label" for="lookThroughSaved${row.id}"><strong>${esc(row.holding)}</strong>: ${esc(row.scheme || "scheme name not found")},
                ${row.as_of ? `portfolio of ${esc(row.as_of)}` : "portfolio date not found"} · ${row.securities} companies</label>
            <button type="button" class="btn btn-link btn-sm p-0" data-remove-portfolio="${row.id}" aria-label="Remove the saved portfolio of ${esc(row.holding)}">Remove</button></li>`).join(""));
        list.querySelectorAll("[data-remove-portfolio]").forEach(button => button.addEventListener("click", () => removeSavedPortfolio(button.dataset.removePortfolio)));
        document.getElementById("lookThroughSavedBlock").hidden = latest.size === 0;
    }).catch(() => {});
}

function removeSavedPortfolio(id) {
    if (!window.confirm("Remove this saved portfolio? Your holdings are not affected.")) return;
    const status = document.getElementById("lookThroughStatus");
    Alfred.fetchJSON(`/api/investments/look-through/saved/${id}/`, { method: "DELETE" })
        .then(() => { status.textContent = "Saved portfolio removed."; return loadSavedPortfolios(); })
        .catch(error => { status.textContent = error.message || "The saved portfolio could not be removed."; });
}

async function submitSavedLookThrough(event) {
    event.preventDefault();
    const status = document.getElementById("lookThroughStatus"), button = document.getElementById("lookThroughSavedSubmit");
    const ids = [...document.querySelectorAll("#lookThroughSaved input:checked")].map(box => Number(box.value));
    if (!ids.length) { status.textContent = "Tick at least one saved portfolio."; document.querySelector("#lookThroughSaved input")?.focus(); return; }
    button.disabled = true;
    status.textContent = "Reading the saved portfolios…";
    try {
        const data = await Alfred.fetchJSON("/api/investments/look-through/saved/", { method: "POST", body: JSON.stringify({ investment: ids }) });
        renderLookThrough(data);
        status.textContent = `Used ${data.funds.length} saved portfolio(s).`;
    } catch (error) {
        document.getElementById("lookThroughResult").replaceChildren();
        status.textContent = error.message || "The saved portfolios could not be read.";
    } finally {
        button.disabled = false;
    }
}

function addLookThroughRow() {
    const rows = document.getElementById("lookThroughRows");
    if (rows.children.length >= 5) return;
    const n = ++lookThroughCount;
    const row = document.createElement("fieldset");
    row.className = "border rounded p-2";
    row.innerHTML = `<legend class="h6 small fw-bold float-none w-auto px-1 mb-1">Fund ${rows.children.length + 1}</legend>
        <div class="row g-2">
            <div class="col-md-5"><label class="form-label small" for="lookThroughHolding${n}">Your holding</label>
                <select class="form-select form-select-sm" id="lookThroughHolding${n}" name="investment" required></select></div>
            <div class="col-md-7"><label class="form-label small" for="lookThroughFile${n}">Its monthly portfolio file</label>
                <input class="form-control form-control-sm" id="lookThroughFile${n}" name="file" type="file" accept=".xlsx,.csv" required></div>
        </div>`;
    rows.append(row);
    // A different file may hold different funds, so an earlier "which fund" choice no longer applies.
    row.querySelector("input[type=file]").addEventListener("change", () => row.querySelector("[data-sheet-choice]")?.remove());
    fillLookThroughHoldings(lookThroughHoldings);
    document.getElementById("lookThroughAdd").disabled = rows.children.length >= 5;
}

function askWhichFund(row, funds, status) {
    row.querySelector("[data-sheet-choice]")?.remove();
    const id = `${row.querySelector("input[type=file]").id}Sheet`;
    const box = document.createElement("div");
    box.className = "col-12";
    box.dataset.sheetChoice = "";
    const label = document.createElement("label");
    label.className = "form-label small";
    label.htmlFor = id;
    label.textContent = "This file has several funds. Which one is this holding?";
    const select = document.createElement("select");
    select.className = "form-select form-select-sm";
    select.id = id;
    select.name = "sheet";
    select.append(new Option("Choose a fund", ""), ...funds.map(fund => new Option(fund.scheme === fund.sheet ? fund.sheet : `${fund.sheet}: ${fund.scheme}`, fund.sheet)));
    box.append(label, select);
    row.querySelector(".row").append(box);
    status.textContent = "This file has several funds. Choose which one belongs to the holding, then show again.";
    select.focus();
}

function fillLookThroughHoldings(items) {
    lookThroughHoldings = items;
    document.querySelectorAll("#lookThroughRows select[name=investment]").forEach(select => {
        const chosen = select.value;
        select.replaceChildren(new Option("Choose a holding", ""), ...items.map(item => new Option(item.asset_name, String(item.id))));
        select.value = items.some(item => String(item.id) === chosen) ? chosen : "";
    });
}

async function submitLookThrough(event) {
    event.preventDefault();
    const status = document.getElementById("lookThroughStatus"), result = document.getElementById("lookThroughResult");
    const button = document.getElementById("lookThroughSubmit");
    const payload = new FormData(), used = [];
    for (const row of document.querySelectorAll("#lookThroughRows fieldset")) {
        const select = row.querySelector("select[name=investment]"), file = row.querySelector("input[type=file]").files[0];
        if (!select.value && !file) continue;
        if (!select.value || !file) {
            status.textContent = "Choose both a holding and its file for each fund, or leave the row empty.";
            (select.value ? row.querySelector("input") : select).focus();
            return;
        }
        payload.append("investment", select.value);
        payload.append("file", file);
        payload.append("sheet", row.querySelector("select[name=sheet]")?.value || "");
        used.push(row);
    }
    if (!payload.has("file")) { status.textContent = "Add at least one fund's portfolio file."; return; }
    const save = document.getElementById("lookThroughSave").checked;
    if (save) payload.append("save", "1");
    button.disabled = true;
    status.textContent = "Reading the files…";
    try {
        const data = await Alfred.fetchJSON("/api/investments/look-through/analyze/", { method: "POST", body: payload });
        if (data.choose) { result.replaceChildren(); askWhichFund(used[data.choose.file_index], data.choose.funds, status); return; }
        renderLookThrough(data);
        const kept = data.funds.filter(fund => fund.saved_snapshot).length;
        status.textContent = save ? `Read ${data.funds.length} file(s). Saved ${kept} portfolio(s).` : `Read ${data.funds.length} file(s). Nothing was saved.`;
        if (save) loadSavedPortfolios();
    } catch (error) {
        result.replaceChildren();
        status.textContent = error.message || "The files could not be read.";
    } finally {
        button.disabled = false;
    }
}

function renderLookThrough(data) {
    const esc = Alfred.escapeHtml;
    const money = value => data.currency ? Alfred.formatCurrency(Number(value), data.currency) : `${Alfred.formatNumber(Number(value), 2)} (currency not recorded)`;
    const names = Object.fromEntries(data.funds.map(fund => [fund.investment_id, fund.holding]));
    const funds = data.funds.map(fund => `<li class="mb-2"><strong>${esc(fund.holding)}</strong>: ${esc(fund.scheme_in_file || "scheme name not found in the file")},
        ${fund.as_of ? `portfolio of ${esc(fund.as_of)}` : "portfolio date not found"} · ${fund.securities} companies · ${esc(fund.opaque_pct)}% not looked through
        ${fund.warnings.map(warning => `<div class="text-warning-emphasis">${esc(warning)}</div>`).join("")}</li>`).join("");
    const overlaps = data.overlaps.map(item => `<li>${esc(names[item.funds[0]])} and ${esc(names[item.funds[1]])}: ${item.common_securities} companies in common, ${esc(item.overlap_pct)}% overlap</li>`).join("");
    const companies = data.companies.slice(0, 15).map(item => `<tr><td>${esc(item.name)}</td><td>${esc(item.sector || "Not stated")}</td><td>${esc(item.country)}</td>
        <td class="text-end">${money(item.amount)}</td><td class="text-end">${esc(item.share_pct)}%</td><td>${item.funds.map(fund => esc(names[fund.investment_id])).join(", ")}</td></tr>`).join("");
    const groups = items => items.slice(0, 10).map(item => `<li>${esc(item.name)}: ${money(item.amount)} (${esc(item.share_pct)}%)</li>`).join("");
    Alfred.setHTML(document.getElementById("lookThroughResult"), `
        <p class="mb-2">Recorded value looked at: <strong>${money(data.total_value)}</strong>. Not looked through (cash, other funds' units, unlisted rows): ${money(data.opaque.amount)} (${esc(data.opaque.share_pct)}%).</p>
        <h3 class="h6">Files</h3><ul class="small">${funds}</ul>
        ${overlaps ? `<h3 class="h6">Overlap between funds</h3><ul class="small">${overlaps}</ul>` : ""}
        <h3 class="h6">Largest companies across your funds</h3>
        <div class="table-responsive"><table class="table table-sm small" id="lookThroughCompanies">
            <caption class="visually-hidden">Largest companies across the chosen funds</caption>
            <thead><tr><th scope="col">Company</th><th scope="col">Sector</th><th scope="col">Country</th><th scope="col" class="text-end">Amount</th><th scope="col" class="text-end">Share</th><th scope="col">In funds</th></tr></thead>
            <tbody>${companies}</tbody></table></div>
        <div class="row g-3 small"><div class="col-md-6"><h3 class="h6">By sector</h3><ul>${groups(data.sectors)}</ul></div>
            <div class="col-md-6"><h3 class="h6">By country</h3><ul>${groups(data.countries)}</ul></div></div>
        <p class="small mb-1">Currency: ${esc(data.currency_exposure)}</p>
        <ul class="small muted mb-0">${data.limits.map(item => `<li>${esc(item)}</li>`).join("")}</ul>`);
}
