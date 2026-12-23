/* One share's chart and measured facts, shares side by side, and the owner's shares together. Every figure comes from the server. */
window.ShareCharts = (() => {
    const $ = id => document.getElementById(id), e = v => Alfred.escapeHtml(String(v ?? ""));
    const API = "/api/investments/research/";
    const dayFormat = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
    const day = iso => dayFormat.format(new Date(`${iso}T00:00:00Z`));
    const move = v => v == null ? "not known" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Alfred.formatNumber(Math.abs(v), 1)}%`;
    const plain = v => v == null ? "not known" : `${Number(v) < 0 ? "−" : ""}${Alfred.formatNumber(Math.abs(v), 2)}`;
    const RANGES = { 1: "1M", 3: "3M", 6: "6M", 12: "1Y", 36: "3Y" };
    const tile = (title, value, copy) => `<article class="metric-card metric-card--compact"><p class="metric-kicker">${title}</p><p class="metric-value share-fact">${value}</p><p class="metric-caption">${copy}</p></article>`;
    const notes = items => `<ul class="small muted mb-0 mt-3">${items.map(item => `<li>${e(item)}</li>`).join("")}</ul>`;
    const dayAxis = { x: { ticks: { maxTicksLimit: 6, maxRotation: 0 } } };
    let count = 0;

    // The share is always the first colour, its index always the quiet one, whatever the view.
    const VIEWS = {
        price: { name: "Price", lines: [["close", "Price", { fill: true }], ["average50", "50-day average", { alfredThin: true }], ["average200", "200-day average", { alfredThin: true, borderDash: [6, 4] }]],
            help: "The two averages smooth out daily noise. A price above both has been rising; that alone does not say it will go on." },
        index: { help: name => `Both start at 100 on the first day shown. The higher line did better over that time. ${name} is the market as a whole.`, marks: [{ y: 100, label: "Start" }] },
        fall: { name: "Fall from peak", lines: [["fall", "Below its highest close so far (%)", { fill: true }]], options: { y: { max: 0 } },
            help: "How far below its highest close the price was each day. Long stretches below zero show how long a buyer at the top had to wait." },
        rsi: { name: "RSI", lines: [["rsi", "RSI, 14 days", {}]], options: { y: { min: 0, max: 100 } }, marks: [{ y: 70, label: "70: risen fast" }, { y: 30, label: "30: fallen fast" }],
            help: "How one-sided the last 14 days were. Above 70 means mostly rises, below 30 mostly falls. Neither says which way it turns next." },
        macd: { name: "MACD", lines: [["macd", "MACD", {}], ["signal", "Signal (its 9-day average)", { alfredThin: true }], ["gap", "Gap (green above, red below)", { type: "bar", alfredGains: [] }]],
            help: "Compares a fast and a slow average of the price. Bars above the line mean the rise is speeding up, bars below that it is slowing down." },
    };

    function press(group, value) {
        group.querySelectorAll("button").forEach(b => { const on = b.value === String(value); b.setAttribute("aria-pressed", String(on)); b.classList.toggle("active", on); });
    }
    const buttons = (label, kind, items) => `<div class="btn-group btn-group-sm share-switch" role="group" aria-label="${label}" data-share-${kind}>${items.map(([value, text]) =>
        `<button type="button" class="btn btn-outline-secondary" value="${value}" aria-pressed="false">${e(text)}</button>`).join("")}</div>`;

    function drawMain(box, data, state) {
        const { chart: c } = data, view = VIEWS[state.view], canvas = box.querySelector("[data-share-main]");
        const end = new Date(`${c.labels.at(-1)}T00:00:00Z`);
        end.setUTCMonth(end.getUTCMonth() - state.months);
        const from = end.toISOString().slice(0, 10), first = Math.max(0, c.labels.findIndex(label => label >= from));
        const cut = values => values.slice(first);
        let sets;
        if (state.view === "index") {
            const start = c.labels.findIndex((_, i) => i >= first && c.index[i] != null);
            const based = values => cut(values).map(v => v == null ? null : Math.round(v / values[start] * 1000) / 10);
            sets = [{ label: data.symbol, data: based(c.close) }, { label: c.index_name, data: based(c.index), alfredThin: true, alfredQuiet: true, spanGaps: true }];
        } else sets = view.lines.map(([key, label, extra]) => ({ label, data: cut(c[key]), ...extra }));
        const name = state.view === "index" ? `Against ${c.index_name}` : view.name;
        const marks = state.view === "price" ? state.marks : view.marks;
        canvas.setAttribute("role", "img");
        canvas.setAttribute("aria-label", `${data.symbol}: ${name}, ${RANGES[state.months]} (chart; its values are in the table below it)`);
        if (state.drawn !== state.view) state.main?.destroy(), state.main = null;
        state.drawn = state.view;
        state.main = Alfred.renderChart(state.main, canvas, { type: "line", data: { labels: cut(c.labels).map(day), datasets: sets },
            options: { alfredMarks: marks || [], scales: { ...dayAxis, ...(view.options || {}) }, plugins: { legend: { display: sets.length > 1 } } } });
        box.querySelector("[data-share-help]").textContent = typeof view.help === "function" ? view.help(c.index_name) : view.help;
        press(box.querySelector("[data-share-view]"), state.view); press(box.querySelector("[data-share-range]"), state.months);
    }

    function drawMoves(box, data) {
        const rows = data.measures.windows, other = new Map((data.against?.windows || []).map(w => [w.label, w.pct]));
        const sets = [{ label: data.symbol, data: rows.map(w => w.pct) }];
        if (data.against) sets.push({ label: data.against.index, data: rows.map(w => other.get(w.label) ?? null), alfredQuiet: true });
        Alfred.renderChart(null, box.querySelector("[data-share-moves]"), { type: "bar", data: { labels: rows.map(w => w.label), datasets: sets },
            options: { plugins: { legend: { display: sets.length > 1 } }, scales: { y: { grace: "8%" } } } });
    }

    function facts(m, a, what) {
        const fall = m.worst_fall, tiles = [];
        tiles.push(tile("Usual ups and downs", m.volatility_pct == null ? "Not known" : `${Alfred.formatNumber(m.volatility_pct, 1)}%`,
            m.volatility_pct == null ? "Too few days to say." : `a year; ${Alfred.formatNumber(m.volatility_month_pct, 1)}% over the last month`));
        tiles.push(tile("Deepest fall", fall ? move(fall.pct) : "None", fall ? `${e(day(fall.peak))} to ${e(day(fall.trough))}; ${fall.recovered ? `back at that level on ${e(day(fall.recovered))}` : "not back at that level since"}` : "It never closed below an earlier high."));
        tiles.push(tile("A bad day", m.bad_day_pct == null ? "Not known" : move(-m.bad_day_pct),
            m.bad_day_pct == null ? "Too few days to say." : `or worse, on 1 day in 20. The worst was ${move(m.worst_day.pct)} on ${e(day(m.worst_day.on))}`));
        tiles.push(tile("Moves with the market", a ? `${Alfred.formatNumber(a.beta, 2)}×` : "Not known", a
            ? `When ${e(a.index)} moved 1%, ${what} moved about ${Alfred.formatNumber(Math.abs(a.beta), 2)}%${a.beta < 0 ? " the other way" : ""} on average. Link: ${Alfred.formatNumber(a.correlation, 2)} (1 means always together, 0 no link)`
            : "No index prices to compare with."));
        return `<div class="soft-grid four-up mt-3">${tiles.join("")}</div>${m.notes.length ? `<p class="small mt-2 mb-0" role="note">${m.notes.map(e).join(" ")}</p>` : ""}`;
    }

    function worth(v) {
        if (v.status !== "estimated") return `<p class="small muted mb-0">No estimate: ${e(v.reason)}</p>`;
        const money = x => `${e(v.currency)} ${plain(x)}`, needs = v.needs;
        const said = needs.beyond ? `growth ${needs.beyond === "above" ? "of more than" : "worse than"} ${plain(needs.pct)}%` : `growth of about ${plain(needs.pct)}%`;
        const field = (name, label, value) => `<div><label class="form-label small mb-1" for="share-${name}-${count}">${label}</label>
            <input class="form-control form-control-sm share-input" id="share-${name}-${count}" data-worth-${name} inputmode="decimal" value="${e(value)}"></div>`;
        return `<p class="mb-2">Today's price of ${money(v.price)} makes sense if the company's free cash flow has <strong>${said} a year</strong> for five years, then slows.
                ${v.past_growth == null ? "" : `Its sales grew ${plain(v.past_growth)}% a year since ${e(day(v.past_from))}.`}</p>
            <div class="d-flex flex-wrap gap-2 align-items-end" role="group" aria-label="Change the numbers">
                ${field("growth", "Growth a year, first 5 years (%)", v.growth)}${field("wanted", "Yearly return you want (%)", v.wanted)}${field("later", "Growth after 10 years (%)", v.later)}
                <button class="btn btn-outline-primary btn-sm" type="button" data-share-worth>Work it out</button></div>
            <p class="small text-danger mb-0" data-share-worth-error role="alert"></p>
            <p class="mt-2 mb-1">With these numbers one share would be worth <strong data-share-worth-value>${money(v.worth)}</strong>.</p>
            <div class="table-responsive" tabindex="0"><table class="table table-sm small mb-0 share-grid"><caption>Worth of one share (${e(v.currency)}) if you change the numbers</caption>
                <thead><tr><th scope="col">Return you want</th>${v.grid.growth.map(g => `<th scope="col" class="text-end">Growth ${plain(g)}%</th>`).join("")}</tr></thead>
                <tbody>${v.grid.wanted.map((w, r) => `<tr><th scope="row">${plain(w)}%</th>${v.grid.worth[r].map((x, i) =>
                    `<td class="text-end${w === v.wanted && v.grid.growth[i] === v.growth ? " share-here" : ""}">${plain(x)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
            <p class="small muted mt-2 mb-0">Results of the year to ${e(day(v.period))}. ${v.limits.map(e).join(" ")}</p>`;
    }

    // Fills box with the share's chart, facts and worth. Resolves false when there is nothing to show, so the caller can fall back.
    async function show(box, symbol, { levels } = {}) {
        const ticket = box.shareTicket = {};
        box.innerHTML = '<p class="small muted mb-0" role="status">Getting three years of daily prices…</p>';
        let data;
        try { data = await Alfred.fetchJSON(`${API}share/?${new URLSearchParams({ symbol })}`); }
        catch (error) {
            if (box.shareTicket === ticket && box.isConnected) box.innerHTML = `<p class="small muted mb-2">The daily chart is not available: ${e(error.message)}</p>`;
            return false;
        }
        if (box.shareTicket !== ticket || !box.isConnected) return true;
        const id = ++count, c = data.chart, span = (new Date(c.labels.at(-1)) - new Date(c.labels[0])) / 2.63e9;  // months of prices
        const ranges = Object.entries(RANGES).filter(([months]) => months === "1" || span > months * .55);
        const views = ["price", ...(c.index_name ? ["index"] : []), "fall", "rsi", "macd"];
        const state = { view: "price", months: span > 6.6 ? 12 : Number(ranges.at(-1)[0]),
            marks: levels ? [{ y: Number(levels.resistance), label: "20-day high" }, { y: Number(levels.support), label: "20-day low" }] : [] };
        box.innerHTML = `<div class="share-view">
            <div class="d-flex flex-wrap justify-content-between gap-2 mb-2">
                ${buttons("What the chart shows", "view", views.map(v => [v, v === "index" ? `Against ${c.index_name}` : VIEWS[v].name]))}
                ${buttons("How far back", "range", ranges)}</div>
            <div class="chart-box chart-box-tall"><canvas id="shareMain${id}" data-share-main></canvas></div>
            <p class="small muted mt-2 mb-0" data-share-help></p>
            <p class="small muted mb-0">${e(data.symbol)}, daily closes in ${e(data.currency || "a currency that is not recorded")} to ${e(day(data.as_of))}, from ${e(data.source || "the price source")}. Not a live quote.</p>
            ${facts(data.measures, data.against, "it")}
            <h3 class="h6 mt-4 mb-2">How much it moved</h3>
            <div class="chart-box"><canvas id="shareMoves${id}" data-share-moves aria-label="${e(data.symbol)}: move over each period, in percent (chart; its values are in the table below it)" role="img"></canvas></div>
            <h3 class="h6 mt-4 mb-2">What does today's price assume?</h3>
            <div data-share-value>${worth(data.value)}</div>${notes(data.limits)}</div>`;
        drawMain(box, data, state); drawMoves(box, data);
        box.querySelector("[data-share-view]").addEventListener("click", event => { const b = event.target.closest("button"); if (b) { state.view = b.value; drawMain(box, data, state); } });
        box.querySelector("[data-share-range]").addEventListener("click", event => { const b = event.target.closest("button"); if (b) { state.months = Number(b.value); drawMain(box, data, state); } });
        // Not a form of its own: the look-up card already sits inside one, and a page cannot nest them.
        const target = box.querySelector("[data-share-value]");
        target.addEventListener("keydown", event => { if (event.key === "Enter" && event.target.matches("input")) { event.preventDefault(); target.querySelector("[data-share-worth]").click(); } });
        target.addEventListener("click", async event => {
            const button = event.target.closest("[data-share-worth]"), fail = target.querySelector("[data-share-worth-error]"), typed = name => target.querySelector(`[data-worth-${name}]`).value.trim();
            if (!button) return;
            button.disabled = true; fail.textContent = "";
            try {
                const again = await Alfred.fetchJSON(`${API}share/?${new URLSearchParams({ symbol: data.symbol, growth: typed("growth"), wanted: typed("wanted"), later: typed("later") })}`);
                target.innerHTML = worth(again.value); target.querySelector("[data-share-worth]")?.focus();
            } catch (error) { fail.textContent = error.message; button.disabled = false; }
        });
        return true;
    }

    let compared;
    async function compare(event) {
        event.preventDefault();
        const box = $("shareCompareResult"), button = event.submitter;
        if (button) button.disabled = true;
        box.innerHTML = '<p class="small muted mb-0">Getting prices and company results…</p>';
        try {
            const c = await Alfred.fetchJSON(`${API}compare/?${new URLSearchParams({ symbols: $("shareCompareSymbols").value })}`);
            const cell = (row, key, unit = "") => row[key] == null ? "not known" : `${plain(row[key])}${unit}`;
            const COLUMNS = [["year_pct", "1-year move", "%"], ["volatility_pct", "Ups and downs a year", "%"], ["worst_fall_pct", "Deepest fall in a year", "%"], ["price_to_earnings", "Price to earnings", ""],
                ["revenue_growth_pct", "Sales growth", "%"], ["net_margin_pct", "Profit margin", "%"], ["debt_to_equity", "Debt to equity", ""]];
            box.innerHTML = `<div class="chart-box chart-box-tall"><canvas id="shareCompareChart" role="img" aria-label="Prices from one starting day at 100 (chart; its values are in the table below it)"></canvas></div>
                <p class="small muted mt-2">Every share starts at 100 on ${e(day(c.labels[0]))}, so 120 means a 20% rise since then.</p>
                <div class="table-responsive" tabindex="0"><table class="table table-sm small" id="shareCompareTable"><caption class="visually-hidden">Shares side by side</caption>
                    <thead><tr><th scope="col">Share</th>${COLUMNS.map(([, title]) => `<th scope="col" class="text-end">${title}</th>`).join("")}<th scope="col">Results to</th></tr></thead>
                    <tbody>${c.rows.map(row => `<tr><th scope="row">${e(row.symbol)}</th>${COLUMNS.map(([key, , unit]) => `<td class="text-end">${cell(row, key, unit)}</td>`).join("")}<td>${row.results_to ? e(day(row.results_to)) : "not known"}</td></tr>`).join("")}</tbody></table></div>
                ${c.skipped.length ? `<p class="small mb-1">Left out: ${c.skipped.map(s => `${e(s.symbol)} (${e(s.reason)})`).join("; ")}</p>` : ""}${notes(c.limits)}`;
            compared = Alfred.renderChart(compared, $("shareCompareChart"), { type: "line", data: { labels: c.labels.map(day), datasets: c.series.map(s => ({ label: s.symbol, data: s.values })) },
                options: { alfredMarks: [{ y: 100, label: "Start" }], scales: dayAxis } });
        } catch (error) { box.innerHTML = `<div class="alert alert-warning mb-0" role="alert">${e(error.message)}</div>`; }
        finally { if (button) button.disabled = false; }
    }

    let mixed;
    async function together(event) {
        const box = $("shareTogetherResult"), button = event.currentTarget;
        button.disabled = true;
        box.innerHTML = '<p class="small muted mb-0">Getting daily prices for your shares…</p>';
        try {
            const t = await Alfred.fetchJSON(`${API}together/`), left = t.left_out.length ? `<p class="small mb-0 mt-2">Not measured here: ${t.left_out.map(e).join(", ")}.</p>` : "";
            if (t.status !== "measured") { box.innerHTML = `<p class="cc-empty mb-0">${e(t.reason)}</p>${left}`; return; }
            const names = t.correlation.symbols;
            box.innerHTML = `<p class="mb-2">You hold ${names.length} measured shares, but the money is spread as if they were <strong>${Alfred.formatNumber(t.acts_like, 1)} equal ones</strong>.</p>
                <div class="chart-box" data-share-mix><canvas id="shareTogetherChart" role="img" aria-label="Each share's part of the money and of the risk, in percent (chart; its values are in the table below it)"></canvas></div>
                <p class="small muted mt-2 mb-0">A share whose risk bar is longer than its money bar swings your total more than its size suggests.</p>
                ${facts(t.measures, t.against, "your mix")}
                <h3 class="h6 mt-4 mb-2">Do they move together?</h3>
                <div class="table-responsive" tabindex="0"><table class="table table-sm small share-links mb-0"><caption>1 means two shares always moved the same way, 0 that they had no link. High numbers mean less protection from holding both.</caption>
                    <thead><tr><th scope="col">Share</th>${names.map(n => `<th scope="col" class="text-end">${e(n)}</th>`).join("")}</tr></thead>
                    <tbody>${t.correlation.rows.map((row, i) => `<tr><th scope="row">${e(names[i])}</th>${row.map(v => `<td class="text-end" style="--link:${Math.round(Math.max(0, v) * 38)}%">${plain(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
                ${left}${notes(t.limits)}`;
            box.querySelector("[data-share-mix]").style.height = `${Math.max(200, 70 + names.length * 52)}px`;
            mixed = Alfred.renderChart(mixed, $("shareTogetherChart"), { type: "bar", data: { labels: names, datasets: [
                { label: "Part of your money (%)", data: t.holdings.map(h => h.money_pct) }, { label: "Part of the risk (%)", data: t.holdings.map(h => h.risk_pct) }] }, options: { indexAxis: "y" } });
        } catch (error) { box.innerHTML = `<div class="alert alert-warning mb-0" role="alert">${e(error.message)}</div>`; }
        finally { button.disabled = false; }
    }

    document.addEventListener("DOMContentLoaded", () => {
        $("shareCompareForm")?.addEventListener("submit", compare);
        $("shareTogetherRun")?.addEventListener("click", together);
    });
    return { show };
})();
