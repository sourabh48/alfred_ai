/* Week plan and guests (3.0), on the kitchen page. kitchen.js reads and saves the one list; this file shows the plan part of it. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const {send, open, badge, button} = window.Kitchen;
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {weekday: "short", day: "numeric", month: "short"});
    const listed = '<span class="chip-neutral">On your shopping list</span>';
    let data = null, plan = null, editing = null;

    const buyRow = row => `<li><span><strong>${esc(row.name)}</strong>: ${esc(row.amount)}<br><small>${[`For ${esc(row.for.join("; "))}`, esc(row.why)].filter(Boolean).join(" · ")}</small></span>${row.listed ? `<span class="ms-auto flex-shrink-0 text-nowrap">${listed}</span>` : ""}</li>`;
    const blocked = why => why ? `<br><small class="text-danger">Not safe to cook now: ${esc(why)}. It is left out of what to buy.</small>` : "";
    const mealRow = (meal, on) => `<li class="flex-wrap${meal.why ? " home-attention-danger" : ""}"><span><strong>${day(on)}: ${esc(meal.name)}</strong> ${meal.cooked ? badge("success", "Cooked") : ""}<br><small>For ${meal.servings}</small>${blocked(meal.why)}</span>
        <span class="ms-auto d-flex flex-wrap gap-1 justify-content-end">${meal.cooked ? "" : button("meal-open", meal.id, "Open", meal.name) + (meal.why ? "" : button("meal-cooked", meal.id, "Cooked it", meal.name))}${button("meal-drop", meal.id, "Remove", meal.name)}</span></li>`;

    function parties() {
        const open = new Set([...$("partyList").querySelectorAll("details[open]")].map(box => box.dataset.keep));
        const more = (id, title, html) => `<details class="mb-2" data-keep="${esc(id)}" ${open.has(id) ? "open" : ""}><summary>${title}</summary>${html}</details>`;
        Alfred.setHTMLIfChanged("partyList", plan.parties.map(row => `<article class="border-bottom pb-3 mb-3" aria-label="${esc(row.name)}">
            <h3 class="h6 mb-1">${esc(row.name)}</h3>
            <p class="small mb-2">${day(row.on)} at ${esc(row.at)} · ${row.people} people${row.guests.length ? ` · ${esc(row.guests.map(guest => [guest.name, guest.diet && guest.diet, guest.allergies && `no ${guest.allergies}`].filter(Boolean).join(", ")).join("; "))}` : ""}</p>
            ${row.budget || row.costs.length ? `<p class="small mb-2">${[row.budget && `Budget ${esc(row.budget_text)}`, row.costs.length && `your costs so far ${esc(row.spent_text)}`, esc(row.left_text)].filter(Boolean).join(" · ")} ${row.over ? badge("warning", "Over budget") : ""}</p>` : ""}
            ${row.dishes.map(dish => dish.why ? `<p class="alert alert-danger" role="alert">${esc(dish.name)} is on the menu but must not be served: ${esc(dish.why)}.</p>` : "").join("")}
            ${more(`menu-${row.id}`, `Menu: ${esc(row.dishes.map(dish => dish.name).join(", ") || "nothing picked yet")}`, `<form data-menu="${esc(row.id)}" class="mt-2">
                ${row.choices.map(dish => `<div class="form-check"><label class="form-check-label"><input class="form-check-input" type="checkbox" value="${esc(dish.id)}" ${row.menu.includes(dish.id) ? "checked" : ""}>${esc(dish.name)}</label></div>`).join("") || "<p class='small'>None of your recipes is right for everybody. Add a recipe first.</p>"}
                ${row.cannot.length ? `<p class="small mt-2 mb-1">Not offered: ${esc(row.cannot.map(dish => `${dish.name} (${dish.why})`).join("; "))}.</p>` : ""}
                <button type="submit" class="btn btn-sm btn-primary mt-2" ${row.choices.length ? "" : "disabled"}>Save menu</button></form>`)}
            ${row.dishes.length ? more(`amounts-${row.id}`, `Amounts for ${row.people}`, row.dishes.map(dish => `<p class="small mb-1 mt-2"><strong>${esc(dish.name)}</strong>: ${esc(dish.lines.map(line => `${line.name} ${line.text}`).join(", "))}</p>`).join(""))
                + more(`buy-${row.id}`, `What to buy: ${row.buy.length ? row.buy.length : "nothing"}`, `<ul class="home-attention-list my-2">${row.buy.map(buyRow).join("") || "<li>You have everything that ALFRED can compare.</li>"}${row.check.map(item => `<li><span><strong>Check ${esc(item.name)}</strong>: ${esc(item.amount)}<br><small>${esc(item.why)}</small></span></li>`).join("")}</ul>
                    ${row.buy.length ? `<button type="button" class="btn btn-sm btn-outline-primary" data-meal="party-shop" data-until="${esc(row.on)}">Add everything planned up to ${day(row.on)} to my shopping list</button>` : ""}`)
                + more(`time-${row.id}`, "When to start", `<ol class="small my-2">${row.steps.map(step => `<li><strong>${step.on === row.on ? "" : `${day(step.on)}, `}${esc(step.at)}</strong> ${esc(step.text)}${step.minutes ? ` (${step.minutes} min)` : ""}</li>`).join("")}</ol>
                    <p class="small">Worked back from serving, with dishes cooking side by side and one person preparing them in turn. The times are the ones in your recipes; larger amounts can take longer.${row.untimed.length ? ` No times written for ${esc(row.untimed.join(", "))}, so they are not in this list.` : ""}</p>`) : ""}
            <div class="d-flex flex-wrap gap-1">${button("party-edit", row.id, "Change", row.name)}${button("party-drop", row.id, "Remove", row.name)}</div></article>`).join("") || '<p class="small">No event yet.</p>');
    }

    function render(next) {
        data = next; plan = data.plan;
        $("planLate").hidden = !plan.late.length;
        Alfred.setHTMLIfChanged("planLate", plan.late.map(meal => mealRow(meal, meal.on).replace("<br>", ' <span class="status-pill status-guarded">Was it cooked?</span><br>')).join(""));
        Alfred.setHTMLIfChanged("planDays", plan.days.map(row => row.meals.map(meal => mealRow(meal, row.on)).join("")).join("") || "<li>Nothing planned yet.</li>");
        const chosen = $("planRecipe").value, names = data.recipes.filter(row => !row.allergy && !row.choice).sort((a, b) => a.name.localeCompare(b.name));
        Alfred.setHTMLIfChanged("planRecipe", `<option value="">Choose</option>${names.map(row => `<option value="${esc(row.id)}">${esc(row.name)}</option>`).join("")}`);
        $("planRecipe").value = names.some(row => row.id === chosen) ? chosen : "";
        $("planOn").min = $("partyOn").min = plan.today; $("planOn").max = plan.until;
        $("planOn").value ||= plan.today;
        $("planSpare").value = plan.spare;
        $("buyCopy").textContent = `For everything planned up to ${day(plan.until)}, guests included: what the dishes need, minus what is in your pantry and still within its date on the day. The earliest dish gets your stock first.`;
        Alfred.setHTMLIfChanged("buyList", plan.buy.map(buyRow).join("") || "<li>Nothing to buy for the plan.</li>");
        $("buyAdd").hidden = !plan.buy.length;
        $("checkBox").hidden = !plan.check.length;
        Alfred.setHTMLIfChanged("checkList", plan.check.map(buyRow).join(""));
        Alfred.setHTMLIfChanged("ideasList", plan.ideas.map(row => `<li class="flex-wrap"><span><strong>${esc(row.name)}</strong><details><summary class="small">${row.score} of 100 points</summary><small>${row.parts.map(part => `${esc(part.name)}: ${part.points} of ${part.of} (${esc(part.why)})`).join("<br>")}</small></details></span>
            <span class="ms-auto">${button("idea", row.id, "Add to plan", row.name)}</span></li>`).join("") || "<li>Add a recipe first.</li>");
        $("ideasLeftOut").textContent = plan.left_out.length ? `Left out: ${plan.left_out.map(row => `${row.name}, ${row.why}`).join("; ")}.` : "";
        parties();
    }
    document.addEventListener("kitchen:read", event => render(event.detail));

    const servings = () => { const row = data?.recipes.find(item => item.id === $("planRecipe").value); if (row) $("planServings").value = row.servings; };
    $("planRecipe").addEventListener("change", servings);
    $("planForm").addEventListener("submit", event => { event.preventDefault(); send("plan_meal", Object.fromEntries(new FormData(event.target)), "Planned."); });
    $("planSpare").addEventListener("change", event => send("spare", {percent: event.target.value}, "Saved."));
    $("buyAdd").addEventListener("click", () => send("shop_plan", {until: plan.until}, "Added to your shopping list."));

    function addRow(template, box, row = {}) {
        const item = $(template).content.firstElementChild.cloneNode(true);
        item.querySelectorAll("[data-field]").forEach(field => { field.value = row[field.dataset.field] ?? ""; });
        $(box).append(item);
        return item;
    }
    const rows = box => [...$(box).children].map(item => Object.fromEntries([...item.querySelectorAll("[data-field]")].map(field => [field.dataset.field, field.value.trim()]))).filter(row => Object.values(row).some(Boolean));
    function edit(row) {
        const form = $("partyForm");
        editing = row?.id ?? null;
        form.reset(); $("partyGuests").replaceChildren(); $("partyCosts").replaceChildren();
        if (row) [...form.elements].forEach(field => { if (field.name) field.value = row[field.name] ?? ""; });
        (row?.guests ?? []).forEach(guest => addRow("guestRow", "partyGuests", guest));
        (row?.costs ?? []).forEach(cost => addRow("costRow", "partyCosts", cost));
        $("partySummary").textContent = row ? `Change ${row.name}` : "Add an event";
        $("partyBox").open = Boolean(row);
        if (row) $("partyName").focus();
    }
    $("guestAdd").addEventListener("click", () => addRow("guestRow", "partyGuests").querySelector("input").focus());
    $("costAdd").addEventListener("click", () => addRow("costRow", "partyCosts").querySelector("input").focus());
    $("partyForm").addEventListener("click", event => {
        const drop = event.target.closest("[data-drop]");
        if (!drop) return;
        const next = $(drop.closest("#partyGuests") ? "guestAdd" : "costAdd");
        drop.closest("[data-row]").remove(); next.focus();
    });
    $("partyForm").addEventListener("submit", async event => {
        event.preventDefault();
        const fields = {...Object.fromEntries(new FormData(event.target)), guests: rows("partyGuests"), costs: rows("partyCosts")};
        if (editing) fields.id = editing;
        if (await send("save_party", fields, "Saved.")) edit(null);
    });
    $("partyList").addEventListener("submit", event => {
        event.preventDefault();
        send("party_menu", {id: event.target.dataset.menu, menu: [...event.target.querySelectorAll("input:checked")].map(box => box.value)}, "Menu saved.");
    });

    document.addEventListener("click", async event => {
        const shop = event.target.closest("[data-meal='party-shop']");
        if (shop) return send("shop_plan", {until: shop.dataset.until}, "Added to your shopping list.");
        const target = event.target.closest("#planLate [data-act], #planDays [data-act], #ideasList [data-act], #partyList [data-act]");
        if (!target || !plan) return;
        const {act, id} = target.dataset, meal = [...plan.late, ...plan.days.flatMap(row => row.meals)].find(row => row.id === id);
        if (act === "idea") { $("planRecipe").value = id; servings(); $("planOn").focus(); }
        else if (act === "party-edit") edit(plan.parties.find(row => row.id === id));
        else if (act === "meal-open" || act === "meal-cooked") {
            if (!await open(meal.recipe, meal.servings, meal.id)) return;
            if (act === "meal-cooked") $("cookedOpen").click(); else $("viewTitle").focus();
        } else if (target.dataset.sure) {
            if (await send(act === "party-drop" ? "remove_party" : "drop_meal", {id}, "Removed.") && editing === id) edit(null);
        } else { target.dataset.sure = "1"; target.textContent = "Really remove?"; }
    });
});
