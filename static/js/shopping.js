/* Shopping (3.0): things to buy and the prices the person recorded. The server compares and adds up; this page only shows it.
   Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/shopping/";
    let data = null, editing = null, at = {item: null, option: null};
    const say = text => { $("shoppingStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const button = (act, item, label, about, extra = "") => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-item="${esc(item)}" ${extra} aria-label="${label}: ${esc(about)}">${label}</button>`;

    function option(item, row) {
        const extra = `data-option="${esc(row.id)}"`, facts = [row.delivery ? (Number(row.delivery) ? `Delivery ${esc(Alfred.formatCurrency(row.delivery, item.currency))}` : "Free delivery") : "Delivery cost not known",
            row.warranty && Number(row.warranty) && `Extra warranty ${esc(Alfred.formatCurrency(row.warranty, item.currency))}`, row.warranty_months !== "" ? `${row.warranty_months} months of warranty` : "Warranty not written", row.life_years && `Should last ${row.life_years} years`];
        return `<li class="flex-wrap"><span><strong>${esc(row.name)}</strong>: ${row.total_text ? `${esc(row.total_text)} in total` : "no price yet"} ${item.best === row.id ? '<span class="status-pill status-low">Lowest cost</span>' : ""} ${row.stale ? '<span class="status-pill status-guarded">Old price</span>' : ""}
            <br><small>${row.price_text ? `Price ${esc(row.price_text)}, seen ${day(row.on)}, ${esc(row.source)} (${esc(row.trust)}). ` : ""}${facts.filter(Boolean).join(" · ")}${row.yearly_text ? ` · ${esc(row.yearly_text)} for each year of use` : ""}${row.history ? `<br>${esc(row.history)}` : ""}</small></span>
            <span class="ms-auto d-flex flex-wrap gap-1 justify-content-end">${button("price", item.id, "Add a price", row.name, extra)}${button("option", item.id, "Change", row.name, extra)}${button("remove_option", item.id, "Remove", row.name, extra)}</span></li>`;
    }

    function render(next) {
        data = next;
        const open = new Set([...document.querySelectorAll("#buyItems details[open]")].map(box => box.dataset.keep));
        Alfred.setHTMLIfChanged("buyItems", data.items.map(item => `<section class="surface-card mb-4" aria-labelledby="buy-${esc(item.id)}">
            <h2 class="page-section-title" id="buy-${esc(item.id)}">${esc(item.name)}</h2>
            <p class="mb-2"><span class="chip-neutral">${esc(item.why_text)}</span> ${item.hit ? '<span class="status-pill status-low">Target reached</span>' : ""} ${item.target ? `<small>Target ${esc(item.target_text)}</small>` : ""}</p>
            <ul class="home-attention-list mb-2">${item.options.map(row => option(item, row)).join("") || "<li>Add a model or a shop to compare.</li>"}</ul>
            ${item.verdict ? `<p class="mb-1"><strong>${esc(item.verdict)}</strong></p>` : ""}
            ${item.missing.length && item.options.length ? `<p class="small mb-1">Not known: ${esc(item.missing.join("; "))}.</p>` : ""}
            ${item.afford ? `<p class="mb-1">${esc(item.afford.text)} ${item.afford.missing.length ? `<small>Still missing: ${esc(item.afford.missing.join(" "))}</small>` : ""} <a href="/recommendations/">See the options side by side</a></p>` : ""}
            ${item.options.length > 1 ? '<p class="small mb-2">This compares cost only. Quality, repairs and return rules are yours to check.</p>' : ""}
            ${item.prices.length ? `<details class="mb-2" data-keep="${esc(item.id)}" ${open.has(item.id) ? "open" : ""}><summary>Prices you recorded (${item.prices.length})</summary><ul class="home-attention-list my-2">${item.prices.map(price =>
                `<li><span><strong>${esc(price.text)}</strong>, ${esc(price.option)}<br><small>${day(price.on)} · ${esc(price.source)} · ${esc(price.trust)}</small></span><span class="ms-auto">${button("remove_price", item.id, "Remove", `${price.text}, ${price.option}`, `data-price="${esc(price.id)}"`)}</span></li>`).join("")}</ul></details>` : ""}
            <div class="d-flex flex-wrap gap-1">${button("option", item.id, "Add a model or shop", item.name)}${button("edit", item.id, "Change", item.name)}${button("remove_buy", item.id, "Remove", item.name)}</div></section>`).join("")
            || '<section class="surface-card mb-4"><p class="mb-0">Nothing here yet.</p></section>');
    }

    const load = async () => { render(await Alfred.fetchJSON(API)); say(""); };
    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})}));
            say(done);
            return true;
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
            $("shoppingStatus").scrollIntoView({block: "center"});
            return false;
        }
    }
    const values = form => Object.fromEntries(new FormData(form));
    const fill = (form, row) => { form.reset(); if (row) [...form.elements].forEach(field => { if (field.name) field.value = row[field.name] ?? ""; }); };
    const hide = () => { $("optionCard").hidden = $("priceCard").hidden = true; };

    function edit(item) {
        editing = item?.id ?? null;
        fill($("buyForm"), item);
        $("buySummary").textContent = item ? `Change ${item.name}` : "Add a thing";
        $("buyBox").open = Boolean(item);
        if (item) $("buyName").focus();
    }
    $("buyForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save_buy", {...values(event.target), ...(editing && {id: editing})}, "Saved.")) edit(null);
    });
    $("optionForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save_option", {id: at.item, ...(at.option && {option: at.option}), ...values(event.target)}, "Saved.")) hide();
    });
    $("priceForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("add_price", {id: at.item, option: at.option, ...values(event.target)}, "Price saved.")) hide();
    });

    document.addEventListener("click", async event => {
        if (event.target.closest("[data-close]")) return hide();
        const record = event.target.closest("[data-ref]");
        if (record) { if (await send("take_price", {id: at.item, option: at.option, ref: record.dataset.ref}, "Price saved.")) hide(); return; }
        const target = event.target.closest("[data-act]");
        if (!target || !data) return;
        const {act, item: id, option: choice, price} = target.dataset, item = data.items.find(row => row.id === id), row = item?.options.find(other => other.id === choice);
        if (!item) return;
        if (act === "edit") return edit(item);
        if (act === "option" || act === "price") {
            hide(); at = {item: id, option: choice ?? null};
            if (act === "option") {
                fill($("optionForm"), row);
                $("optionTitle").textContent = row ? `Change ${row.name}` : `A model or shop for ${item.name}`;
                $("optionCard").hidden = false; $("optionName").focus();
            } else {
                $("priceForm").reset(); $("priceOn").value = $("priceOn").max = data.today;
                $("priceTitle").textContent = `A price for ${row.name}`;
                $("recordBox").hidden = !item.records.length;
                Alfred.setHTML($("recordList"), item.records.map(found => `<li><span><strong>${esc(found.text)}</strong><br><small>${day(found.on)} · ${esc(found.source)}</small></span><span class="ms-auto"><button type="button" class="btn btn-sm btn-outline-secondary" data-ref="${esc(found.ref)}" aria-label="Use this price: ${esc(found.text)} on ${day(found.on)}">Use this price</button></span></li>`).join(""));
                $("priceCard").hidden = false; $("priceAmount").focus();
            }
        } else if (target.dataset.sure) {
            if (await send(act, {id, ...(choice && {option: choice}), ...(price && {price})}, "Removed.")) { hide(); if (editing === id) edit(null); }
        } else { target.dataset.sure = "1"; target.textContent = "Really remove?"; }
    });

    load().catch(error => say(error.message || "Your list could not be opened."));
    window.addEventListener("pageshow", event => { if (event.persisted) load().catch(error => say(error.message)); });  // Back shows the kept page: read the list again
});
