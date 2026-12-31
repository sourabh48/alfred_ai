/* Bills (3.0): what is due, marking it paid, a UPI code to scan, and filling the form from a bill.
   Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/bills/";
    let data = null, editing = null, paying = null;
    const say = text => { $("billsStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const left = days => days < 0 ? `${-days} day${days === -1 ? "" : "s"} late` : days === 0 ? "today" : `in ${days} day${days === 1 ? "" : "s"}`;
    const today = () => { const now = new Date(); return new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())); };
    const button = (act, row, label, tone = "outline-secondary") => `<button type="button" class="btn btn-sm btn-${tone}" data-act="${act}" data-id="${esc(row.id)}" aria-label="${label} ${esc(row.name)}">${label}</button>`;

    function openRow(row) {
        const facts = [row.late_fee_text && `Late fee ${esc(row.late_fee_text)}`, row.repeat !== "0" && esc(row.repeat_text), row.reference && `Customer ${esc(row.reference)}`, esc(row.note)].filter(Boolean).join(" · ");
        const seen = row.seen_paid ? `<br><small>A payment of this amount went to ${esc(row.seen_paid.to)} on ${day(row.seen_paid.on)}. Was that this bill?</small>` : "";
        return `<li class="flex-wrap"><span><strong>${esc(row.name)}</strong>: ${row.amount_text ? esc(row.amount_text) : "amount not entered"}
            <br><small>${esc(row.kind_text)} · due ${day(row.due_on)}, ${left(row.days)}${facts ? ` · ${facts}` : ""}</small>${seen}</span>
            <span class="ms-auto d-flex flex-wrap gap-1">${row.days < 0 ? '<span class="status-pill status-high align-self-center">Late</span>' : row.days <= 7 ? '<span class="status-pill status-guarded align-self-center">Soon</span>' : ""}
            ${button("pay", row, "Mark as paid", "primary")}${row.upi_link ? button("code", row, "Show UPI code") : ""}${button("edit", row, "Change")}${button("remove", row, "Remove")}</span></li>`;
    }

    function render(next) {
        data = next;
        const open = data.bills.filter(row => row.open), paid = data.bills.filter(row => row.paid.length);
        $("billsTotal").textContent = open.length ? [data.totals.length ? `${data.totals.join(" and ")} to pay in the next 30 days.` : "", data.unknown ? `${data.unknown} bill${data.unknown === 1 ? " has" : "s have"} no amount yet.` : ""].filter(Boolean).join(" ") : "";
        Alfred.setHTMLIfChanged("billsOpen", open.map(openRow).join("") || "<li>No bills to pay. Add the first one below.</li>");
        Alfred.setHTMLIfChanged("billsPaid", paid.map(row => `<li class="flex-wrap"><span><strong>${esc(row.name)}</strong>: ${esc(row.paid[0].text)} on ${day(row.paid[0].on)}
            ${row.paid.length > 1 ? `<details><summary class="small">${row.paid.length - 1} earlier</summary><ul class="small mb-0">${row.paid.slice(1).map(item => `<li>${esc(item.text)} on ${day(item.on)}</li>`).join("")}</ul></details>` : ""}</span>
            <span class="ms-auto d-flex gap-1">${button("unpay", row, "Undo")}${row.open ? "" : button("remove", row, "Remove")}</span></li>`).join("") || "<li>Nothing marked as paid yet.</li>");
        energy();
    }

    function energy() {
        const rows = data.bills.filter(row => row.energy.length);
        $("energy").hidden = !rows.length;
        Alfred.setHTMLIfChanged("energyBills", rows.map(row => {
            const slabs = row.slabs.rows || [], title = `${esc(row.name)}${row.reference ? ` (customer ${esc(row.reference)})` : ""}`;
            return `<h3 class="h6">${title}</h3><ul class="home-attention-list mb-2">${row.energy.map((bill, index) => `<li class="flex-wrap"><span><strong>${bill.units ? `${esc(bill.units)} units` : "Units not entered"}</strong>${bill.amount_text ? `, ${esc(bill.amount_text)}` : ""}${bill.per_unit ? `: ${esc(bill.per_unit)} a unit` : ""}
                <br><small>Due ${day(bill.due)}${bill.paid ? "" : ", not paid yet"}${bill.change ? ` · ${esc(bill.change)}` : ""}</small>${bill.slabs ? `<br><small>${esc(bill.slabs)}</small>` : ""}</span>
                ${bill.paid ? `<form class="ms-auto d-flex gap-1" data-units="${esc(row.id)}" data-due="${esc(bill.due)}"><input class="form-control form-control-sm" style="width: 7rem" name="units" inputmode="decimal" maxlength="12" required value="${esc(bill.units)}" aria-label="Units on the bill of ${esc(row.name)} due ${day(bill.due)}"><button class="btn btn-sm btn-outline-secondary" type="submit" aria-label="Save units of the bill due ${day(bill.due)}">Save units</button></form>` : ""}</li>`).join("")}</ul>
                <details class="mb-4"><summary class="btn btn-sm btn-outline-primary">${slabs.length ? `Slabs from your bill of ${day(row.slabs.on)}` : "Add the slabs on your bill"}</summary>
                <form class="row g-2 mt-1" data-slabs="${esc(row.id)}"><p class="small col-12 mb-0">Copy the energy charge table from your own bill. ALFRED does not know your supplier's prices, and takes each price only for the units inside its step. Leave the last limit empty for "above that".</p>
                <div class="col-12"><label class="form-label" for="slabOn-${esc(row.id)}">Date of that bill</label><input class="form-control" style="max-width: 12rem" id="slabOn-${esc(row.id)}" name="on" type="date" required value="${esc(row.slabs.on || "")}"></div>
                ${Array.from({length: Math.max(5, slabs.length)}, (_, index) => `<div class="col-6 col-md-3"><input class="form-control" name="upto" inputmode="decimal" maxlength="12" placeholder="Up to units" aria-label="Slab ${index + 1}: up to units" value="${esc(slabs[index]?.upto ?? "")}"></div><div class="col-6 col-md-3"><input class="form-control" name="rate" inputmode="decimal" maxlength="12" placeholder="Price of a unit" aria-label="Slab ${index + 1}: price of a unit" value="${esc(slabs[index]?.rate ?? "")}"></div>`).join("")}
                <div class="col-12"><button class="btn btn-primary" type="submit">Save slabs</button></div></form></details>`;
        }).join(""));
    }
    $("energyBills").addEventListener("submit", event => {
        event.preventDefault();
        const form = event.target, {units, due, slabs} = form.dataset;
        if (units) { send("set_units", {id: units, due, units: form.elements.units.value}, "Units saved."); return; }
        const upto = [...form.querySelectorAll("[name=upto]")], rate = [...form.querySelectorAll("[name=rate]")];
        const rows = upto.map((field, index) => ({upto: field.value.trim(), rate: rate[index].value.trim()})).filter(row => row.upto || row.rate);
        send("save_slabs", {id: slabs, on: form.elements.on.value, rows}, rows.length ? "Slabs saved." : "Slabs removed.");
    });
    const unitsField = () => { $("billUnitsBox").hidden = $("billKind").value !== "electricity"; };
    $("billKind").addEventListener("change", unitsField);

    const fill = row => [...$("billForm").elements].forEach(field => { if (field.name) field.value = row[field.name] ?? ""; });
    const load = async () => { unitsField(); render(await Alfred.fetchJSON(API)); say(""); };

    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})}));
            say(done);
            return true;
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
            return false;
        }
    }

    function edit(row) {
        editing = row?.id ?? null;
        $("billSame").hidden = true;
        if (row) fill(row); else $("billForm").reset();
        unitsField();
        $("billAddTitle").textContent = row ? `Change ${row.name}` : "Add a bill";
        $("billCancel").hidden = !row;
        $("billMore").open = Boolean(row && (row.late_fee || row.upi || row.reference || row.note));
        if (row) $("billName").focus();
    }

    const formFields = () => Object.fromEntries(new FormData($("billForm")));
    async function save(fields) {
        if (await send("save_bill", fields, "Saved.")) { edit(null); $("readForm").reset(); Alfred.setHTML($("readResult"), ""); }
    }
    // Next month's copy of a bill already in the list: the person chooses, so one bill never becomes two by accident.
    const plain = value => String(value ?? "").trim().toLowerCase();
    const sameBill = fields => data.bills.find(row => row.open && ((plain(row.name) === plain(fields.name) && row.kind === fields.kind) || (plain(fields.reference) && plain(row.reference) === plain(fields.reference))));
    $("billForm").addEventListener("submit", event => {
        event.preventDefault();
        if (!data) return;
        const fields = formFields(), same = editing ? null : sameBill(fields);
        if (!same) { save(editing ? {...fields, id: editing} : fields); return; }
        $("billSameText").textContent = `${same.name} is already in your list: ${same.amount_text || "amount not entered"}, due ${day(same.due_on)}. Is this the same bill?`;
        $("billSame").dataset.id = same.id;
        $("billSame").hidden = false;
        $("billSameUpdate").focus();
    });
    $("billForm").addEventListener("input", () => { $("billSame").hidden = true; });
    $("billSameNew").addEventListener("click", () => save(formFields()));
    $("billSameUpdate").addEventListener("click", () => {
        const old = data.bills.find(row => row.id === $("billSame").dataset.id), fields = formFields();
        if (!old) { $("billSame").hidden = true; say("That bill is no longer in your list."); return; }
        // What the new bill does not say stays as saved, except the amount: an old amount is not the new one.
        for (const name of ["late_fee", "upi", "reference", "note"]) fields[name] = fields[name] || old[name];
        if (fields.repeat === "0") fields.repeat = old.repeat;
        save({...fields, name: old.name, kind: old.kind, id: old.id});
    });
    // A field left empty inside the closed box could not show its message.
    $("billForm").addEventListener("invalid", () => { $("billMore").open = true; }, true);
    $("billCancel").addEventListener("click", () => edit(null));
    $("payForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("pay_bill", {...Object.fromEntries(new FormData(event.target)), id: paying}, "Marked as paid.")) { $("payForm").hidden = true; $("billCode").hidden = true; }
    });
    $("payCancel").addEventListener("click", () => { $("payForm").hidden = true; });

    $("readForm").addEventListener("submit", async event => {
        event.preventDefault();
        const box = $("readResult"), file = $("readFile").files[0], text = $("readText").value.trim(), submit = event.target.querySelector("button");
        if (!file && !text) { box.textContent = "Choose a file or paste the message first."; return; }
        const body = new FormData();
        if (file) body.append("file", file); else body.append("text", text);
        submit.disabled = true; box.textContent = "Reading the bill…";
        try {
            const result = await Alfred.fetchJSON(`${API}read/`, {method: "POST", body});
            edit(null); fill(result.fields); unitsField(); $("billMore").open = Boolean(result.fields.late_fee || result.fields.reference);
            Alfred.setHTML(box, `${result.warning ? `<div class="alert alert-danger">${esc(result.warning)} Check with the biller before you pay.</div>` : ""}
                <p>${result.missing.length ? `Not clear on the bill: ${esc(result.missing.join(", "))}. Please type ${result.missing.length === 1 ? "it" : "them"} in.` : "Filled in. Check it against the bill, then save."}</p>`);
            $("billName").focus();
        } catch (error) { box.textContent = error.message || "This could not be read. Type the bill in instead."; }
        finally { submit.disabled = false; }
    });

    document.addEventListener("click", async event => {
        const target = event.target.closest("[data-act]");
        if (!target || !data) return;
        const {act, id} = target.dataset, row = data.bills.find(item => item.id === id);
        if (!row) return;
        if (act === "edit") edit(row);
        else if (act === "unpay") send("unpay_bill", {id}, "The payment mark was undone.");
        else if (act === "pay") {
            paying = id;
            $("payWho").textContent = `${row.name}, due ${day(row.due_on)}`;
            $("payAmount").value = row.amount;
            if (row.seen_paid) $("payOn").value = row.seen_paid.on; else $("payOn").valueAsDate = today();
            $("payForm").hidden = false; $("payAmount").focus();
        } else if (act === "code") {
            const box = $("billCode");
            try {
                const {svg} = await Alfred.fetchJSON(`${API}${encodeURIComponent(id)}/code/`);
                Alfred.setHTML(box, `<p class="mb-2">Scan with any UPI app to pay <strong>${esc(row.amount_text)}</strong> to <strong>${esc(row.upi)}</strong>. Your app shows the name; check it before you approve.</p>
                    <div style="width: 12rem">${svg}</div><a class="btn btn-sm btn-outline-primary mt-2" href="${esc(row.upi_link)}">Open in a UPI app on this device</a>`);
            } catch (error) { box.textContent = error.message || "The code could not be made."; }
            box.hidden = false; box.scrollIntoView({block: "nearest"});
        } else if (target.dataset.sure) send("remove_bill", {id}, "Removed.");
        else { target.dataset.sure = "1"; target.textContent = "Really remove?"; target.setAttribute("aria-label", `Really remove ${row.name}?`); }
    });

    load().catch(error => say(error.message || "Your bills could not be opened."));
    window.addEventListener("pageshow", event => { if (event.persisted) load().catch(error => say(error.message)); });  // Back shows the kept page: read the list again
});
