/* Taxes > File your return (L3-ITR): what the AIS and Form 26AS say beside the person's own records, and the checklist.
   Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? "")), API = "/api/ai/tax-filing/";
    if (!$("taxFiling")) return;
    let data = null;
    const say = text => { $("taxFilingStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const STATE = {match: ["status-good", "Matches"], different: ["status-high", "Different"], missing: ["status-guarded", "On one side only"], unsure: ["status-guarded", "Not checked"], waiting: ["status-guarded", "Needs the other file"]};
    const pill = state => `<span class="status-pill ${STATE[state][0]} ms-auto">${STATE[state][1]}</span>`;
    const lines = (title, rows, about) => rows.length ? `<h4 class="h6 mt-3">${title}</h4><ul class="home-attention-list mb-0">${rows.map(row => `<li class="flex-wrap"><span><strong>${esc(row.name)}</strong><br><small>${about(row)}</small><br><small>${esc(row.why)}</small></span>${pill(row.state)}</li>`).join("")}</ul>` : "";

    function deadline(row) {
        if (!row.dates.due) return "<p>ALFRED has no checked filing dates for this year.</p>";
        const passed = row.days_left < 0;
        return `<p class="mb-1">${passed ? `The normal date, ${day(row.dates.due)}, has passed. You can file late until <strong>${day(row.dates.late)}</strong>; a late fee may apply.` : `File by <strong>${day(row.dates.due)}</strong>, in ${row.days_left} day${row.days_left === 1 ? "" : "s"}.`} A return already filed can be corrected until ${day(row.dates.revise)}.</p>
            <p class="small">From the <a href="${esc(data.source.url)}" target="_blank" rel="noopener noreferrer">${esc(data.source.name)}</a>, read on ${day(data.source.read_on)}. The government sometimes moves these dates: check the portal.</p>`;
    }

    function figures(row) {
        const found = row.figures;
        if (!row.files.length) return "";
        if (found.why) return `<p class="mt-3 mb-0">${esc(found.why)}</p>`;
        return `<p class="mt-3 mb-2">Income taxed at the normal rates: <strong>${Alfred.formatCurrency(Number(found.income))}</strong>. Tax already deducted: <strong>${Alfred.formatCurrency(Number(found.deducted))}</strong>.
            ${found.left_out.length ? `Not in that sum: ${esc(found.left_out.join(", "))}.` : ""}</p>
            <div class="d-flex flex-wrap gap-2"><button type="button" class="btn btn-sm btn-primary" data-tax="figures" data-year="${esc(row.year)}">Compare the old and new rules with this</button>
            ${found.sales.length ? `<button type="button" class="btn btn-sm btn-outline-secondary" data-tax="sales" data-year="${esc(row.year)}">Put the ${found.sales.length} sale${found.sales.length === 1 ? "" : "s"} in the form below</button>` : ""}</div>`;
    }

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("taxFilingYears", data.years.map((row, index) => `<details class="mb-3" ${index ? "" : "open"}><summary class="h5">Return for ${esc(row.year)}</summary>
            <div class="mt-2">${deadline(row)}
            <label class="form-label" for="taxWho-${esc(row.year)}">Your income</label>
            <select class="form-select mb-3" id="taxWho-${esc(row.year)}" data-who="${esc(row.year)}">${data.who.map(item => `<option value="${esc(item.id)}"${item.id === row.who ? " selected" : ""}>${esc(item.name)}</option>`).join("")}</select>
            <ul class="home-attention-list mb-3">${row.steps.map(step => `<li><label class="d-flex gap-2 w-100"><input class="form-check-input flex-shrink-0" type="checkbox" data-step="${esc(step.id)}" data-year="${esc(row.year)}"${step.done ? " checked" : ""}><span>${esc(step.text)}</span></label></li>`).join("")}</ul>
            ${row.files.map(file => `<p class="mb-1">${esc(file.name)}: ${file.entries} entr${file.entries === 1 ? "y" : "ies"} read on ${day(file.read_on)}. <button type="button" class="btn btn-sm btn-outline-secondary" data-tax="remove" data-form="${esc(file.form)}" data-year="${esc(row.year)}" aria-label="Remove the ${esc(file.name)} lines of ${esc(row.year)}">Remove</button></p>`).join("")}
            ${row.notes.map(note => `<div class="alert alert-warning py-2 mb-2">${esc(note)}</div>`).join("")}
            ${lines("Tax deducted from you", row.tax, item => [item.ais && `AIS: ${esc(item.ais)}`, item["26as"] && `Form 26AS: ${esc(item["26as"])}`].filter(Boolean).join(" · "))}
            ${lines("Income", row.income, item => `${esc(item.kind)} · Reported: ${esc(item.reported || "nothing")} · Your records: ${esc(item.mine || "nothing")}`)}
            ${figures(row)}</div></details>`).join("") || "<p>No return is open now.</p>");
    }

    const load = async () => render(await Alfred.fetchJSON(API));
    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})}));
            say(done);
        } catch (error) {
            await load().catch(() => {});
            say(error.message || "Nothing was changed.");
        }
    }

    $("taxFileForm").addEventListener("submit", async event => {
        event.preventDefault();
        const form = event.target, submit = form.querySelector("button"), body = new FormData();
        body.append("file", $("taxFile").files[0]);
        submit.disabled = true; say("Reading the file…");
        try {
            const next = await Alfred.fetchJSON(`${API}read/`, {method: "POST", body});
            render(next); form.reset();
            say(`${next.kept.form} for ${next.kept.year} read and compared.`);
        } catch (error) { say(error.message || "This file could not be read."); }
        finally { submit.disabled = false; }
    });
    $("taxFilingYears").addEventListener("change", event => {
        const {who, step, year} = event.target.dataset;
        if (who) send("who", {year: who, who: event.target.value}, "Saved. The dates follow it.");
        else if (step) send("step", {year, step, done: event.target.checked}, "Saved.");
    });
    $("taxFilingYears").addEventListener("click", event => {
        const target = event.target.closest("[data-tax]");
        if (!target) return;
        const row = data.years.find(item => item.year === target.dataset.year), found = row?.figures;
        if (target.dataset.tax === "remove") {
            if (target.dataset.sure) send("remove_file", {year: row.year, form: target.dataset.form}, "Removed.");
            else { target.dataset.sure = "1"; target.textContent = "Really remove?"; target.removeAttribute("aria-label"); }
        } else if (target.dataset.tax === "figures") {
            const form = $("taxInputForm");
            form.financial_year.value = row.year; form.annual_income.value = found.income; form.tax_deducted.value = found.deducted;
            form.requestSubmit(); form.annual_income.focus();
        } else {
            const rows = $("capitalGainsRows"), form = $("capitalGainsForm");
            rows.replaceChildren();
            form.annual_income.value = found.income;
            for (const sale of found.sales) {
                addCapitalGainRow();
                const field = name => rows.lastElementChild.querySelector(`[name="${name}"]`);
                field("asset_type").value = sale.equity ? "listed_equity" : "other"; field("stt_paid").checked = sale.equity;
                field("sold").value = sale.sold; field("sale_value").value = sale.sale_value; field("cost").value = sale.cost;
            }
            say("The sales are in the form below. Check the kind of each, and type when you bought it and what it cost: the AIS often leaves that out.");
            rows.querySelector('[name="bought"]').focus();
        }
    });
    load().catch(error => say(error.message || "Your list could not be opened."));
});
