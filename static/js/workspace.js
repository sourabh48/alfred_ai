// One chart look for every page: a colour-blind-safe palette chosen per theme, quiet axes, readable tooltips.
// The palette lives in workspace.css (--series-1..8 per theme) so charts and legend dots share one source.
// Charts whose values are rupees: their tooltips and axes carry ₹ in Indian digit grouping.
const MONEY_CHARTS = new Set(["dashboardMonthlyChart", "netWorthChart", "dashboardCategoryChart", "expenseTrend", "budgetForecastChart", "loanTrendChart",
    "allocationChart", "growthChart", "gainsChart", "homeMoneyChart", "familyNetChart", "taxComparisonChart", "bikeServiceCostChart", "bikeServiceMixChart", "salaryChart"]);
const chartTheme = {series: [], other: "", surface: "", gain: "", loss: "", ink: "", dark: false};
// Colour follows the thing, not its position or rank, on every chart. The slots carry no red or green: those two mean
// gain and loss only. A category past the eighth takes a lighter step of a slot, and its name is always written beside it.
const SERIES_SLOT = {Expenses: 0, Spending: 0, Loans: 1, "Loan payments": 1, "Detected loan repayments": 1, Income: 2, "Income left before investments": 2, Investments: 3, "Card payments": 5, "Money out": 6, Other: -1};
const SLICE_SLOT = {};
["Rent", "Loan / EMI", "Groceries", "Investment", "Food", "Credit Card Payment", "Travel", "Shopping", "Bills", "Fuel", "Utilities",
    "Subscription", "Entertainment", "Transfer", "Health", "Income / Refund"].forEach((name, i) => { SLICE_SLOT[name] = i; });
["Equity", "Gold", "Debt", "Mutual Fund", "Crypto", "REIT", "Cash / Liquid"].forEach((name, i) => { SLICE_SLOT[name] = [0, 3, 2, 5, 4, 7, 6][i]; });
Object.assign(SLICE_SLOT, {Other: -1, "Everything else": -1});
const sliceSlot = (label, index) => SLICE_SLOT[label] ?? index;
const slotColor = slot => slot < 0 || slot > 15 ? chartTheme.other : chartTheme.series[slot % 8] + (slot > 7 ? "99" : "");
// The dot beside a name in a list that stands in for a chart's legend.
const sliceDotClass = (label, index) => {
    const slot = sliceSlot(label, index);
    return slot < 0 || slot > 15 ? "legend-dot legend-dot-other" : `legend-dot legend-dot-${slot % 8 + 1}${slot > 7 ? " legend-dot-light" : ""}`;
};
// A colour that fades down the plot: soft under a line, nearly solid in a bar.
const fade = (color, from, to) => context => {
    const area = context.chart.chartArea;
    if (!area) return color + from;
    const paint = context.chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
    paint.addColorStop(0, color + from); paint.addColorStop(1, color + to);
    return paint;
};
// Motion lengths come from the design tokens in alfred2.css, so charts and the rest of the page keep one rhythm.
const motionMs = token => matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : parseFloat(getComputedStyle(document.documentElement).getPropertyValue(token)) || 0;
const chartMotion = () => ({duration: motionMs("--t-chart"), easing: "easeOutQuart",
    delay: ctx => ctx.type === "data" && ctx.mode === "default" ? Math.min(ctx.dataIndex * 20, 160) : 0});  // bars follow each other on the first draw
// Lines draw themselves from left to right once. The picture is only uncovered: every point is at its real value throughout.
function drawIn(chart) {
    const started = performance.now(), length = motionMs("--t-chart");
    const step = now => {
        if (!chart.ctx) return;  // the page removed this chart meanwhile
        chart.$drawn = length ? Math.min((now - started) / length, 1.3) : 1.3;  // the last part brings in the value label
        if (chart.$drawn >= 1.3) delete chart.$drawn;
        chart.draw();
        if (chart.$drawn !== undefined) requestAnimationFrame(step);
    };
    chart.$drawn = 0;
    requestAnimationFrame(step);
}
const chartValue = (chart, value) => MONEY_CHARTS.has(chart.canvas.id) ? Alfred.formatCurrency(value) : Alfred.formatNumber(value, 2);
const isCartesian = chart => Boolean(chart.scales.x && chart.scales.y);
function bubble(chart, x, y, text) {  // a small value label pointing at the latest point or a ring's figure
    const {ctx} = chart, pad = 8, height = 22;
    ctx.save();
    ctx.font = `600 12px ${Chart.defaults.font.family}`;
    const width = ctx.measureText(text).width + pad * 2;
    const left = Math.max(2, Math.min(x - width / 2, chart.width - width - 2));
    const above = y - height - 12 >= 0, top = above ? y - height - 12 : y + 12;
    ctx.fillStyle = chartTheme.dark ? "#2b2e57" : "#16183a";
    ctx.beginPath(); ctx.roundRect(left, top, width, height, 7); ctx.fill();
    ctx.beginPath();
    if (above) { ctx.moveTo(x - 5, top + height); ctx.lineTo(x + 5, top + height); ctx.lineTo(x, top + height + 5); }
    else { ctx.moveTo(x - 5, top); ctx.lineTo(x + 5, top); ctx.lineTo(x, top - 5); }
    ctx.fill();
    ctx.fillStyle = "#ffffff"; ctx.textBaseline = "middle"; ctx.textAlign = "left";
    ctx.fillText(text, left + pad, top + height / 2 + 1);
    ctx.restore();
}
// Arrow keys read a chart one point at a time, with the same tooltip a mouse gets and the values spoken.
function chartKeys(canvas) {
    if (canvas.dataset.chartKeys) return;
    canvas.dataset.chartKeys = "on"; canvas.tabIndex = 0;
    const say = text => {
        let live = document.getElementById("chartLive");
        if (!live) {
            live = Object.assign(document.createElement("p"), {id: "chartLive", className: "visually-hidden"});
            live.setAttribute("role", "status"); document.body.append(live);
        }
        live.textContent = text;
    };
    const point = (chart, index) => {
        const sets = chart.data.datasets.map((_, i) => i).filter(i => index !== null && chart.isDatasetVisible(i) && chart.getDatasetMeta(i).data[index]);
        const active = sets.map(datasetIndex => ({datasetIndex, index}));
        const at = active.length ? chart.getDatasetMeta(sets[0]).data[index].getCenterPoint() : {x: 0, y: 0};
        chart.setActiveElements(active); chart.tooltip?.setActiveElements(active, at); chart.update("none");
        if (active.length) say([].concat(chart.data.labels[index]).join(" ") + ": " + sets.map(i => {
            const value = chart.data.datasets[i].data[index], name = chart.data.datasets[i].label;
            return (name ? name + " " : "") + (typeof value === "number" ? chartValue(chart, value) : "not recorded");
        }).join(", "));
    };
    canvas.addEventListener("keydown", event => {
        const chart = Chart.getChart(canvas), last = (chart?.data.labels || []).length - 1;
        if (!chart || last < 0) return;
        const now = chart.getActiveElements()[0]?.index;
        const next = {ArrowRight: now === undefined ? 0 : Math.min(now + 1, last), ArrowLeft: now === undefined ? last : Math.max(now - 1, 0),
            Home: 0, End: last, Escape: null}[event.key];
        if (next === undefined) return;
        event.preventDefault(); point(chart, next);
    });
    canvas.addEventListener("blur", () => { const chart = Chart.getChart(canvas); if (chart) point(chart, null); });
}
// A row-sized trend line. Real values only: fewer than two gives nothing, so the caller shows no line at all.
function sparkline(values, label) {
    const points = (values || []).map(Number).filter(Number.isFinite);
    if (points.length < 2) return "";
    const low = Math.min(...points), span = Math.max(...points) - low;
    const at = points.map((v, i) => [(i * 92 / (points.length - 1) + 4).toFixed(1), (span ? 26 - (v - low) * 20 / span : 16).toFixed(1)]);
    const line = at.map(p => p.join(",")).join(" "), end = at.at(-1);
    return `<svg class="spark" viewBox="0 0 100 32" preserveAspectRatio="none" role="img" aria-label="${Alfred.escapeHtml(label)}">
        <polygon class="spark-fill" points="4,32 ${line} 96,32"/><polyline class="spark-line" points="${line}"/>
        <line class="spark-end" x1="${end[0]}" y1="${end[1]}" x2="${end[0]}" y2="${end[1]}"/></svg>`;
}
// How much something moved: an arrow and words as well as the colour. Green and red only for gains and losses;
// spending or income going up is neither good nor bad by itself, so it stays plain.
function changeChip(percent, {gain = false, words = ""} = {}) {
    if (percent === null || percent === undefined || !Number.isFinite(Number(percent))) return "";
    const value = Number(percent), way = value > 0 ? "up" : value < 0 ? "down" : "same";
    const tone = gain && value ? (value > 0 ? "gain" : "loss") : "plain";
    return `<span class="change-chip change-${tone}"><i class="fa-solid fa-${{up: "arrow-up", down: "arrow-down", same: "minus"}[way]}" aria-hidden="true"></i><span class="visually-hidden">${{up: "up ", down: "down ", same: "no change "}[way]}</span>${Alfred.formatNumber(Math.abs(value), 1)}%</span>${words ? ` <span class="change-words">${Alfred.escapeHtml(words)}</span>` : ""}`;
}
// A server trend ({values, change}) as a line and a chip; months are named so the comparison is plain.
function trendRow(trend, name) {
    if (!trend) return "";
    const line = sparkline(trend.values, `${name}, last ${trend.values.length} complete months`);
    const chip = trend.change ? changeChip(trend.change.percent, {words: `${trend.change.month} against ${trend.change.against}`}) : "";
    return line || chip ? `<div class="trend-row">${line}<span>${chip}</span></div>` : "";
}
Object.assign(Alfred, {sparkline, sliceDotClass, changeChip, trendRow});
let chartTables = 0;
// UI2-006: every chart also gives its numbers as a table under it, for screen readers, print and anyone who prefers figures.
function chartTable(chart) {
    const canvas = chart.canvas, labels = chart.data.labels || [], sets = chart.data.datasets || [];
    if (!canvas.isConnected || !labels.length || !sets.length) return;
    canvas.id ||= `alfredChart${++chartTables}`;
    const anchor = canvas.parentElement.children.length === 1 && !canvas.parentElement.matches(".surface-card, .card, .card-body, section") ? canvas.parentElement : canvas;
    let box = document.querySelector(`details.chart-table[data-chart="${canvas.id}"]`);
    if (!box) {
        box = document.createElement("details");
        box.className = "chart-table"; box.dataset.chart = canvas.id;
        box.innerHTML = '<summary>Show these values as a table</summary><div class="table-responsive" tabindex="0"><table class="table table-sm mb-0"><caption></caption><thead></thead><tbody></tbody></table></div>';
        anchor.after(box);
    }
    const money = MONEY_CHARTS.has(canvas.id), e = Alfred.escapeHtml;
    const cell = value => {
        const number = value && typeof value === "object" ? value.y ?? value.r ?? null : value;
        if (number === null || number === undefined || Number.isNaN(Number(number))) return "Not recorded";
        return money ? Alfred.formatCurrency(number) : Alfred.formatNumber(number, 2);
    };
    box.querySelector("caption").textContent = (canvas.getAttribute("aria-label") || "Chart").replace(/ \(chart;.*\)$/, "");
    Alfred.setHTMLIfChanged(box.querySelector("thead"), `<tr><th scope="col">Item</th>${sets.map((set, i) => `<th scope="col" class="text-end">${e(set.label || (sets.length === 1 ? "Value" : `Series ${i + 1}`))}</th>`).join("")}</tr>`);
    Alfred.setHTMLIfChanged(box.querySelector("tbody"), labels.map((label, row) => `<tr><th scope="row">${e(Array.isArray(label) ? label.join(" ") : label)}</th>${sets.map(set => `<td class="text-end">${e(cell((set.data || [])[row]))}</td>`).join("")}</tr>`).join(""));
}
function styleCharts(dark) {
    if (!window.Chart) return;
    const ink = dark ? "#b9bcd8" : "#4c5170", grid = dark ? "#262849" : "#e6e8f2";
    const css = getComputedStyle(document.documentElement);
    Object.assign(chartTheme, {series: [1,2,3,4,5,6,7,8].map(n=>css.getPropertyValue(`--series-${n}`).trim()),
        other: css.getPropertyValue("--series-other").trim(), surface: dark ? "#13142a" : "#ffffff", dark,
        gain: css.getPropertyValue("--ok").trim(), loss: css.getPropertyValue("--bad").trim(), ink: css.getPropertyValue("--alfred-ink").trim()});
    const d = Chart.defaults;
    Object.assign(d, { color: ink, borderColor: grid, maintainAspectRatio: false, locale: "en-IN" });
    const isMoney = chart => MONEY_CHARTS.has(chart.canvas.id);
    d.font.family = getComputedStyle(document.body).fontFamily; d.font.size = 12;
    Object.assign(d.animation, chartMotion());
    d.transitions.change = {animation: {duration: motionMs("--t-change"), easing: "easeOutQuart", delay: 0}};  // old figures glide to new ones
    d.transitions.active = {animation: {duration: motionMs("--t-hover")}};
    d.plugins.tooltip.animation = {duration: motionMs("--t-hover"), easing: "easeOutQuart"};
    Object.assign(d.plugins.legend.labels, { usePointStyle: true, pointStyle: "circle", boxWidth: 8, boxHeight: 8, padding: 14,
        // A series with nothing recorded is left out of the legend rather than shown as an empty promise.
        filter: (item, data) => item.datasetIndex === undefined || (data.datasets[item.datasetIndex]?.data || []).some(v => Number(v)) });
    Object.assign(d.plugins.tooltip, { backgroundColor: dark ? "#0c0d1f" : "#16183a", padding: 10, cornerRadius: 10, boxPadding: 4,
        usePointStyle: true, titleFont: { weight: "600" } });
    // Hover anywhere above a month to read it; rings still need the pointer on a slice.
    Object.assign(d.interaction, { mode: "index", intersect: false });
    ["doughnut", "pie", "polarArea", "radar"].forEach(type => { Chart.overrides[type].interaction = { mode: "nearest", intersect: type !== "radar" }; });
    d.plugins.tooltip.callbacks.label = ctx => {
        const name = ctx.dataset.label || ctx.label || "";
        const value = isMoney(ctx.chart) && typeof ctx.raw === "number" ? Alfred.formatCurrency(ctx.raw) : ctx.formattedValue;
        return name ? `${name}: ${value}` : value;
    };
    d.scale.grid.color = grid; d.scale.border.display = false; d.scale.ticks.padding = 6;
    // Per-type scale defaults hold only what they override, so whole objects are assigned.
    d.scales.category.grid = { display: false };
    const compact = new Intl.NumberFormat("en-IN", { notation: "compact", maximumFractionDigits: 1 });
    d.scales.linear.ticks = { maxTicksLimit: 6, callback(value) { return (value < 0 ? "−" : "") + (isMoney(this.chart) ? "₹" : "") + compact.format(Math.abs(value)); } };
    Object.assign(d.scales.radialLinear, { grid: { color: grid }, angleLines: { color: grid },
        pointLabels: { color: ink, font: { size: 12 } }, ticks: { display: false, maxTicksLimit: 5 } });
    if (!Chart.registry.plugins.get("alfredLook")) Chart.register({
        id: "alfredLook",
        beforeInit(chart) {
            const lines = chart.config.data.datasets.every(ds => (ds.type || chart.config.type) === "line"), still = matchMedia("(prefers-reduced-motion: reduce)").matches;
            chart.$entrance = !still && lines && !chart.options.alfredSeen;
            if (still || lines || chart.options.alfredSeen) chart.options.animation = false;  // for the first drawing only
        },
        afterInit(chart) {  // a chart is an image to a screen reader: name it after its card heading
            const canvas = chart.canvas;
            if (!canvas.getAttribute("aria-label")) {
                const heading = canvas.closest(".surface-card, .card, section")?.querySelector("h2, h3, h5, .card-title");
                canvas.setAttribute("role", "img");
                canvas.setAttribute("aria-label", `${heading ? heading.textContent.trim() : "Chart"} (chart; its values are in the table below it)`);
            }
            chartKeys(canvas);
        },
        afterUpdate(chart) {
            chartTable(chart);
            if (chart.$entrance && chart.width) { chart.$entrance = false; drawIn(chart); }  // a chart in a closed tab waits until it is seen
            if (!chart.$settled && chart.width) { chart.$settled = true; if (chart.options.animation === false) chart.options.animation = chartMotion(); }
        },
        beforeUpdate(chart) {
            const surface=chartTheme.surface;
            if(matchMedia("(prefers-reduced-motion: reduce)").matches) chart.options.animation=false;
            const stacked = Boolean(chart.options.scales?.y?.stacked), many = (chart.data.labels || []).length > 24;
            chart.data.datasets.forEach((ds, index) => {
                const c = slotColor(ds.alfredQuiet ? -1 : SERIES_SLOT[ds.label] ?? index).slice(0, 7);
                if (ds.alfredKeepColors) return;  // e.g. severity, which keeps its status colours
                const type = ds.type || chart.config.type;
                if (["doughnut", "pie", "polarArea"].includes(type) || ds.alfredByPoint) {
                    ds.backgroundColor = (ds.data || []).map((_, j) => slotColor(sliceSlot([].concat(chart.data.labels[j]).join(" "), j)));
                    Object.assign(ds, { borderColor: surface, borderWidth: 2, hoverOffset: 4, borderRadius: type === "polarArea" ? 0 : 6 });
                    if (type === "bar") Object.assign(ds, { borderWidth: 0, maxBarThickness: 24 });
                } else if (ds.alfredGains) {  // above the line is a gain, below it a loss; the signed amount is written on the bar
                    Object.assign(ds, { backgroundColor: (ds.data || []).map(v => Number(v) < 0 ? chartTheme.loss : chartTheme.gain), borderRadius: 4, borderWidth: 0, maxBarThickness: 24 });
                } else if (type === "bar") {
                    Object.assign(ds, { backgroundColor: fade(c, "ff", "b3"), hoverBackgroundColor: c, borderColor: surface, borderRadius: 4, maxBarThickness: 24,
                        borderWidth: stacked ? { top: 2 } : 0 });  // the 2px surface gap between stacked parts
                } else {
                    Object.assign(ds, { borderColor: c, backgroundColor: type === "radar" ? c + "26" : fade(c, "59", "00"), pointBackgroundColor: c, pointBorderColor: surface,
                        pointBorderWidth: 2, pointRadius: many ? 0 : ds.pointRadius ?? 4, pointHoverRadius: many ? 4 : 7, borderWidth: ds.alfredThin ? 1.75 : 2.5, borderCapStyle: "round", borderJoinStyle: "round",
                        tension: ds.tension ?? 0.3, cubicInterpolationMode: "monotone" });  // monotone: the curve never rises above or dips below the real values
                }
            });
        },
        beforeDatasetDraw(chart, {index}) {  // a glowing line in the dark theme only
            chart.ctx.save();
            const ds = chart.data.datasets[index];
            if (chartTheme.dark && chart.getDatasetMeta(index).type === "line" && !ds.alfredKeepColors) { chart.ctx.shadowColor = ds.borderColor; chart.ctx.shadowBlur = 12; }
        },
        afterDatasetDraw(chart) { chart.ctx.restore(); },
        beforeDatasetsDraw(chart) {  // a line drawing itself in, then a hairline through the point being read
            if (chart.$drawn !== undefined) {
                const {left, top, width, height} = chart.chartArea, part = 1 - (1 - Math.min(chart.$drawn, 1)) ** 3;
                chart.$covered = true;
                chart.ctx.save(); chart.ctx.beginPath(); chart.ctx.rect(left - 14, top - 20, (width + 28) * part, height + 40); chart.ctx.clip();
            }
            const active = chart.getActiveElements()[0];
            if (!active || !isCartesian(chart) || chart.options.indexAxis === "y") return;
            const {ctx, chartArea} = chart;
            ctx.save(); ctx.strokeStyle = Chart.defaults.color; ctx.globalAlpha = .45; ctx.lineWidth = 1;
            ctx.beginPath(); ctx.moveTo(active.element.x, chartArea.top); ctx.lineTo(active.element.x, chartArea.bottom); ctx.stroke(); ctx.restore();
        },
        afterDatasetsDraw(chart) {
            const sets = chart.data.datasets, {ctx} = chart;
            if (chart.$covered) { chart.$covered = false; ctx.restore(); }
            const ring = sets[0]?.alfredCentre;
            if (ring && chartTheme.ink) {  // the ring's total, given by the server, never added up here
                const {x, y} = chart.getDatasetMeta(0).data[0]?.getProps(["x", "y"], true) || {};
                if (x === undefined) return;
                ctx.save(); ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = chartTheme.ink;
                ctx.font = `700 18px ${Chart.defaults.font.family}`; ctx.fillText(ring.text, x, y - 7);
                ctx.fillStyle = Chart.defaults.color; ctx.font = `12px ${Chart.defaults.font.family}`; ctx.fillText(ring.label, x, y + 13);
                ctx.restore();
                return;
            }
            const area = chart.chartArea;
            (chart.config.options?.alfredMarks || []).forEach(mark => {  // a named level across the plot, e.g. RSI 70; off the scale it is left out
                const y = chart.scales.y?.getPixelForValue(mark.y);
                if (!(y >= area.top && y <= area.bottom)) return;
                ctx.save(); ctx.strokeStyle = ctx.fillStyle = Chart.defaults.color; ctx.globalAlpha = .7; ctx.lineWidth = 1; ctx.setLineDash([4, 4]);
                ctx.beginPath(); ctx.moveTo(area.left, y); ctx.lineTo(area.right, y); ctx.stroke();
                ctx.globalAlpha = 1; ctx.font = `11px ${Chart.defaults.font.family}`; ctx.textBaseline = y - area.top < 16 ? "top" : "bottom";
                ctx.fillText(mark.label, area.left + 4, y + (y - area.top < 16 ? 3 : -3)); ctx.restore();
            });
            if (!isCartesian(chart) || sets.length !== 1 || chart.getActiveElements().length || !chart.isDatasetVisible(0)) return;
            const points = chart.getDatasetMeta(0).data, data = sets[0].data || [];
            if (sets[0].alfredGains) {
                const flat = chart.options.indexAxis === "y";
                ctx.save(); ctx.fillStyle = chartTheme.ink; ctx.textAlign = "center"; ctx.font = `600 11px ${Chart.defaults.font.family}`;
                points.forEach((bar, i) => {
                    const text = sets[0].alfredGains[i];
                    if (text && flat) {
                        ctx.textBaseline = "middle"; ctx.textAlign = data[i] < 0 ? "right" : "left"; ctx.fillText(text, bar.x + (data[i] < 0 ? -6 : 6), bar.y); return;
                    }
                    if (!text || ctx.measureText(text).width > chart.chartArea.width / points.length - 4) return;  // no room: the tooltip and table carry it
                    ctx.textBaseline = data[i] < 0 ? "top" : "bottom"; ctx.fillText(text, bar.x, bar.y + (data[i] < 0 ? 4 : -4));
                });
                ctx.restore();
            } else if (chart.getDatasetMeta(0).type === "line") {
                const last = data.findLastIndex(v => typeof v === "number");
                if (chart.$drawn < 1) return;  // the label joins when the line has reached its point
                ctx.save(); ctx.globalAlpha = chart.$drawn === undefined ? 1 : (chart.$drawn - 1) / .3;
                if (last >= 0 && points[last]) bubble(chart, points[last].x, points[last].y, chartValue(chart, data[last]));
                ctx.restore();
            }
        },
    });
    // Charts already drawn keep their resolved axis colours, so repaint them for the new theme.
    Object.values(Chart.instances).forEach(chart => {
        Object.values(chart.options.scales || {}).forEach(scale => {
            scale.ticks.color = ink; scale.grid.color = grid;
            if (scale.pointLabels) scale.pointLabels.color = ink;
            if (scale.angleLines) scale.angleLines.color = grid;
        });
        chart.update("none");
    });
}

// Runs draw once this part of the page is near the screen. A canvas far down (Home) also gets Chart.js loaded and styled by then.
Alfred.whenNear = (canvas, draw) => new IntersectionObserver((entries, watch) => {
    if (!entries.at(-1).isIntersecting) return;
    watch.disconnect();
    if (window.Chart || !canvas.dataset.charts) { draw(); return; }
    const script = document.createElement("script");
    script.src = canvas.dataset.charts;
    script.onload = () => { styleCharts(document.documentElement.dataset.theme === "dark"); draw(); };
    document.head.append(script);
}, {rootMargin: "400px"}).observe(canvas);

document.addEventListener("DOMContentLoaded", () => {
    matchMedia("(prefers-reduced-motion: reduce)").addEventListener("change",()=>{
        if(!window.Chart)return;
        Object.values(Chart.instances).forEach(chart=>{chart.stop();chart.options.animation=chartMotion();});
        styleCharts(document.documentElement.dataset.theme==="dark");
    });
    const theme = document.getElementById("workspaceTheme");
    function setTheme(dark) {
        document.documentElement.dataset.theme = dark ? "dark" : "light";
        theme.textContent = dark ? "Light" : "Dark";
        theme.setAttribute("aria-pressed", String(dark));
        theme.setAttribute("aria-label", dark ? "Use light appearance" : "Use dark appearance");
        styleCharts(dark);
    }
    window.alfredSetTheme = setTheme;  // the shell follows Windows with it until a theme is chosen
    let preference;
    try { preference = localStorage.getItem("alfred.appearance"); } catch (_) { /* Locked-down browser. */ }
    setTheme(preference ? preference === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
    theme.addEventListener("click", () => {
        const dark = document.documentElement.dataset.theme !== "dark";
        setTheme(dark);
        try { localStorage.setItem("alfred.appearance", dark ? "dark" : "light"); } catch (_) { /* Theme still applies. */ }
    });
    function markNavigation() {
        const banking = location.pathname === "/expenses/" && location.hash === "#bankAccountsPanel";
        document.querySelectorAll("#sidebarMenu a.nav-link").forEach(link => {  // not the Search button
            if (location.pathname === "/settings/" && link.getAttribute("href").startsWith("/settings/")) link.classList.toggle("active", link.getAttribute("href") === "/settings/");
            if (location.pathname === "/expenses/" && link.getAttribute("href").startsWith("/expenses/")) link.classList.toggle("active", banking ? link.hash === "#bankAccountsPanel" : !link.hash);
            if (link.classList.contains("active")) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
        });
    }
    markNavigation(); window.addEventListener("hashchange", markNavigation);
    const menu = document.getElementById("sidebarMenu");
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && menu) {
            const toggle = document.querySelector('[aria-controls="sidebarMenu"]');
            const close = () => { bootstrap.Collapse.getOrCreateInstance(menu).hide(); toggle.focus(); };
            if (menu.classList.contains("show")) close();
            else if (menu.classList.contains("collapsing") && toggle.getAttribute("aria-expanded") === "true") menu.addEventListener("shown.bs.collapse", close, {once: true});
        }
    });
    document.querySelectorAll('[data-table-controls]').forEach(controls => {
        const body = document.getElementById(controls.dataset.tableControls);
        const search = controls.querySelector('input'), order = controls.querySelector('select');
        const observer = new MutationObserver(apply);
        function apply() {
            observer.disconnect();
            const focused = body.contains(document.activeElement) ? document.activeElement : null;
            const rows = [...body.rows].filter(row=>row.cells.length>1);
            rows.forEach((row,index)=>{row.dataset.originalOrder ??= String(index)});
            const sorted = [...rows].sort((a,b)=>order.value ? a.cells[controls.dataset.tableControls==='loanTableBody'?1:0].textContent.localeCompare(b.cells[controls.dataset.tableControls==='loanTableBody'?1:0].textContent)*(order.value==='asc'?1:-1) : Number(a.dataset.originalOrder)-Number(b.dataset.originalOrder));
            // Moving a row while a button in it is being pressed loses the click, so rows move only when their order changes.
            if (sorted.some((row,index)=>row!==rows[index])) sorted.forEach(row=>body.append(row));
            let matches = 0, retained = 0;
            rows.forEach(row => {
                const match = row.textContent.toLowerCase().includes(search.value.toLowerCase());
                const selected = Boolean(row.querySelector('input[type=checkbox]:checked'));
                row.hidden = !match && !selected; matches += match; retained += !match && selected;
            });
            controls.querySelector('[data-table-count]').textContent = `${matches} ${matches === 1 ? 'record' : 'records'} shown${retained ? ` · ${retained} selected ${retained === 1 ? 'record' : 'records'} kept for review` : ''}`;
            focused?.focus({preventScroll:true});
            observer.observe(body,{childList:true});
        }
        search.addEventListener('input',apply); order.addEventListener('change',apply); body.addEventListener('change',apply); apply();
    });
    const bankBody = document.getElementById('bankAccountsBody');
    if (bankBody) {
        const status = document.getElementById('bankAccountsStatus'), refresh = document.getElementById('bankAccountsRefresh');
        const previous = document.getElementById('bankAccountsPrevious'), next = document.getElementById('bankAccountsNext');
        let page = 1, generation = 0, active = true;
        function currencyPicker(account) {
            // FIN-15: confirm a not-recorded account currency once; the server refuses a change after postings.
            const select = document.createElement('select'); select.className = 'form-select form-select-sm';
            select.setAttribute('aria-label', `Currency of ${account.nickname || account.bank_name || 'this account'}`);
            [['','Not recorded'],['INR','INR'],['USD','USD'],['EUR','EUR'],['GBP','GBP']].forEach(([value,label])=>select.append(new Option(label,value)));
            select.addEventListener('change', async () => {
                if (!select.value) return;
                select.disabled = true;
                try { await Alfred.fetchJSON(`/api/expenses/accounts/${account.id}/`,{method:'PATCH',body:JSON.stringify({currency:select.value})}); await loadAccounts(); status.textContent = `Account currency recorded. ${status.textContent}`; }
                catch (error) { status.textContent = error.message; select.value = ''; select.disabled = false; }
            });
            return select;
        }
        function balanceFix(account) {
            // Audit 2026-12-22: old imports saved some balances wrongly; the owner sees why and saves the right figure.
            const form = document.createElement('form'), input = document.createElement('input'), save = document.createElement('button');
            const name = account.nickname || account.bank_name || 'this account'; form.className = 'd-flex flex-wrap gap-2 mt-1';
            const note = document.createElement('p'); note.className = 'small text-warning-emphasis w-100 mb-0'; note.textContent = account.balance_check;
            input.type = 'number'; input.step = '0.01'; input.className = 'form-control form-control-sm w-auto'; input.setAttribute('aria-label', `Correct balance of ${name}`);
            save.className = 'btn btn-sm btn-outline-primary'; save.textContent = 'Save balance'; save.setAttribute('aria-label', `Save balance of ${name}`);
            form.append(note, input, save);
            form.addEventListener('submit', async event => {
                event.preventDefault();
                if (!window.confirm(input.value === '' ? `Mark the balance of ${name} as unavailable?` : `Save ${Alfred.formatCurrency(input.value, account.currency || 'INR')} as the balance of ${name}?`)) return;
                save.disabled = true;
                try { await Alfred.fetchJSON(`/api/expenses/accounts/${account.id}/`,{method:'PATCH',body:JSON.stringify({current_balance:input.value === '' ? null : input.value})}); await loadAccounts(); status.textContent = `Balance saved. ${status.textContent}`; }
                catch (error) { status.textContent = error.message; save.disabled = false; }
            });
            return form;
        }
        async function loadAccounts() {
            const ticket = ++generation; refresh.disabled = true; previous.disabled = true; next.disabled = true;
            bankBody.setAttribute('aria-busy','true'); status.textContent = 'Loading your recorded accounts.';
            try {
                let pagination;
                const result = await Alfred.fetchJSON(`/api/expenses/accounts/?page=${page}&page_size=25`,{onResponse:response=>{pagination={count:response.headers.get('X-Total-Count'),previous:response.headers.get('X-Has-Previous')==='true',next:response.headers.get('X-Has-Next')==='true'}}});
                if (!active || ticket !== generation) return;
                const accounts = result.results || result; bankBody.replaceChildren();
                accounts.forEach(account => {
                    const row = document.createElement('tr');
                    const reference = /^\*{4}\d{4}$/.test(account.masked_account_number) ? account.masked_account_number : 'Reference hidden';
                    const balance = account.current_balance === null || account.current_balance === undefined ? 'Balance unavailable' : Alfred.formatCurrency(account.current_balance, account.currency || 'INR') + (account.currency && account.currency !== 'INR' ? ' · kept out of rupee totals' : '');
                    const since = account.balance_since_statement || {};
                    const rolled = since.status === 'estimated' ? ` · about ${Alfred.formatCurrency(since.estimated_balance, account.currency || 'INR')} now, from the ${since.anchor_date} statement plus ${since.entries} later ${since.entries === 1 ? 'entry' : 'entries'} (estimate, not a bank quote${since.same_day_not_counted ? `; ${since.same_day_not_counted} same-day ${since.same_day_not_counted === 1 ? 'entry' : 'entries'} not counted` : ''})` : '';
                    [account.nickname || account.bank_name || 'Bank account',reference,account.account_type,balance + rolled,account.currency || currencyPicker(account),account.is_active?'Active':'Inactive'].forEach(value=>{const cell=document.createElement('td');cell.append(value);row.append(cell)});
                    if (account.balance_check) row.children[3].append(balanceFix(account));
                    bankBody.append(row);
                });
                status.textContent = accounts.length ? `${pagination.count ?? accounts.length} owned accounts · page ${page} · latest recorded balances, not live bank quotes` : 'No bank accounts recorded. Imported statements can create owned accounts.';
                previous.disabled = !pagination.previous; next.disabled = !pagination.next;
            } catch (error) { if (active && ticket === generation) status.textContent = error.message; }
            finally { refresh.disabled = false; bankBody.setAttribute('aria-busy','false'); }
        }
        refresh.addEventListener('click',loadAccounts);
        previous.addEventListener('click',()=>{page--;loadAccounts()}); next.addEventListener('click',()=>{page++;loadAccounts()});
        window.addEventListener('pagehide',()=>{active=false;generation++;bankBody.replaceChildren();status.textContent=''});
        window.addEventListener('pageshow',event=>{active=true;if(event.persisted)loadAccounts()});
        loadAccounts();
    }
});

// Long pages get an "On this page" bar so a section is one click away instead of a long scroll.
document.addEventListener("DOMContentLoaded", () => {
    const main = document.getElementById("alfredMainScroll"), title = main?.querySelector(".alfred-hero h1");
    if (!title || main.querySelector("nav.page-index, [data-no-page-index], .page-tabs")) return;  // no page title to sit under, a hand-made index, or a page that opts out (Home is short)
    const headings = [...main.querySelectorAll("h2")].filter(h => !h.closest(".alfred-hero, [hidden], .modal")
        && h.offsetParent !== null && /^[A-Za-z]/.test(h.textContent.trim())).slice(0, 14);
    if (headings.length < 4) return;
    const used = new Set();
    const nav = document.createElement("nav");
    nav.className = "page-index page-index-auto"; nav.setAttribute("aria-label", "On this page");
    headings.forEach(h => {
        if (!h.id) {
            let id = "section-" + h.textContent.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
            while (document.getElementById(id) || used.has(id)) id += "-2";
            h.id = id;
        }
        used.add(h.id);
        const link = document.createElement("a");
        const label = h.textContent.trim().replace(/\s+/g, " ").replace(/[.!]$/, "");
        link.href = "#" + h.id; link.textContent = label.length > 34 ? label.slice(0, 34).replace(/\s+\S*$/, "") + "…" : label;
        nav.append(link);
    });
    title.parentElement.append(nav);
});

// ALFRED 2.0 shell (owner 2026-12-17): a slim icon rail that the top-bar button widens to show labels (remembered on
// this PC), each icon's label shown beside it on hover or keyboard focus, and the theme following Windows until the
// person picks one.
document.addEventListener("DOMContentLoaded", () => {
    const root = document.documentElement, rail = document.getElementById("railToggle"), menu = document.getElementById("sidebarMenu");
    function setRail(open, remember) {
        root.classList.toggle("rail-open", open);
        if (rail) { rail.setAttribute("aria-pressed", String(open)); rail.setAttribute("aria-label", open ? "Hide menu labels" : "Show menu labels"); }
        if (remember) try { localStorage.setItem("alfred.rail", open ? "open" : "closed"); } catch (_) { /* Still applies now. */ }
    }
    setRail(root.classList.contains("rail-open"), false);
    rail?.addEventListener("click", () => setRail(!root.classList.contains("rail-open"), true));
    // The rail scrolls, so a label beside it is placed on screen (position: fixed) at its icon's height.
    let shown = null;
    menu?.addEventListener("pointerover", event => place(event.target.closest(".nav-link, summary")));
    menu?.addEventListener("focusin", event => place(event.target.closest(".nav-link, summary")));
    menu?.addEventListener("scroll", () => place(shown), {passive: true});
    function place(item) {
        if (!item || root.classList.contains("rail-open")) return;
        shown = item;
        // Measured on the next frame: focusing a link scrolls it into view only after the focus event.
        requestAnimationFrame(() => {
            const box = item.getBoundingClientRect();
            item.style.setProperty("--tip-y", `${Math.round(box.top + box.height / 2)}px`);
        });
    }
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", event => {
        let chosen = null;
        try { chosen = localStorage.getItem("alfred.appearance"); } catch (_) { /* No saved choice. */ }
        if (!chosen) window.alfredSetTheme?.(event.matches);
    });
});

// Settings > Appearance: theme (Windows, light or dark) and accent colour, kept on this PC like the top-bar switch.
document.addEventListener("DOMContentLoaded", () => {
    const box = document.getElementById("settingsAppearance");
    if (!box) return;
    const root = document.documentElement, status = document.getElementById("appearanceStatus");
    const get = key => { try { return localStorage.getItem(key); } catch (_) { return null; } };
    const put = (key, value) => { try { value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); } catch (_) { /* Applies until the page closes. */ } };
    const tick = (name, value) => { const input = box.querySelector(`input[name="${name}"][value="${value}"]`); if (input) input.checked = true; };
    tick("appearanceTheme", get("alfred.appearance") || "system");
    tick("appearanceAccent", root.dataset.accent || "violet");
    box.addEventListener("change", event => {
        const {name, value} = event.target;
        if (name === "appearanceTheme") {
            put("alfred.appearance", value === "system" ? null : value);
            window.alfredSetTheme?.(value === "system" ? matchMedia("(prefers-color-scheme: dark)").matches : value === "dark");
            status.textContent = value === "system" ? "ALFRED now follows the Windows theme." : `${value === "dark" ? "Dark" : "Light"} theme saved on this PC.`;
        } else if (name === "appearanceAccent") {
            if (value === "violet") delete root.dataset.accent; else root.dataset.accent = value;
            put("alfred.accent", value === "violet" ? null : value);
            status.textContent = `${event.target.parentElement.textContent.trim()} accent saved on this PC.`;
        }
    });
    // The top-bar switch also saves a theme; keep the radios in step with it.
    document.getElementById("workspaceTheme")?.addEventListener("click", () => tick("appearanceTheme", root.dataset.theme));
});

// ALFRED 2.0 notifications (owner reference sheet 2026-12-17): the bell shows how many things need the owner; the drawer
// lists them from /api/notifications/ (server-rendered, read-only). The count is re-read at most every five minutes, and when
// the window comes back into view after that, so moving between pages does not recompute it each time.
document.addEventListener("DOMContentLoaded", () => {
    const bell = document.getElementById("notifyBell"), drawer = document.getElementById("notifyDrawer");
    if (!bell || !drawer) return;
    const body = document.getElementById("notifyBody"), badge = document.getElementById("notifyCount"), KEY = "alfred.notify", FRESH = 5 * 60 * 1000;
    let loading = null;
    function show(count) {
        badge.hidden = !count;
        badge.textContent = count > 9 ? "9+" : String(count);
        bell.setAttribute("aria-label", count ? `Notifications, ${count} need${count === 1 ? "s" : ""} you` : "Notifications");
    }
    function load() {
        loading ??= fetch("/api/notifications/", {credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
            .then(response => { if (!response.ok) throw new Error(String(response.status)); return response.text().then(html => [html, Number(response.headers.get("X-Alfred-Count") || 0)]); })
            .then(([html, count]) => {
                try { sessionStorage.setItem(KEY, JSON.stringify({count, at: Date.now()})); } catch (_) { /* The badge still updates. */ }
                show(count);
                return html;
            })
            .finally(() => { loading = null; });
        return loading;
    }
    function stale() {
        try { const saved = JSON.parse(sessionStorage.getItem(KEY) || "null"); if (saved && Date.now() - saved.at < FRESH) { show(saved.count); return false; } } catch (_) { /* Read again. */ }
        return true;
    }
    if (stale()) load().catch(() => {});
    document.addEventListener("visibilitychange", () => { if (!document.hidden && drawer.hidden && stale()) load().catch(() => {}); });
    function close(returnFocus) {
        if (drawer.hidden) return;
        drawer.classList.remove("is-open");
        drawer.hidden = true;
        bell.setAttribute("aria-expanded", "false");
        if (returnFocus) bell.focus();
    }
    function open() {
        drawer.hidden = false;
        requestAnimationFrame(() => drawer.classList.add("is-open"));
        bell.setAttribute("aria-expanded", "true");
        drawer.focus();
        body.setAttribute("aria-busy", "true");
        load().then(html => { body.innerHTML = html; })
            .catch(() => { body.innerHTML = '<p class="cc-empty notify-empty" role="alert">Notifications could not be read just now. Try again in a moment.</p>'; })
            .finally(() => body.setAttribute("aria-busy", "false"));
    }
    bell.addEventListener("click", () => (drawer.hidden ? open() : close(true)));
    document.getElementById("notifyClose")?.addEventListener("click", () => close(true));
    drawer.addEventListener("keydown", event => { if (event.key === "Escape") { event.stopPropagation(); close(true); } });
    document.addEventListener("pointerdown", event => { if (!drawer.hidden && !drawer.contains(event.target) && !bell.contains(event.target)) close(false); });
});
