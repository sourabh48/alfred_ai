/* Kitchen (3.0): the pantry and the person's own recipes. The server does all amounts, scaling and matching; this page only shows them.
   Every change carries the list's revision, so a second window never overwrites the first. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/kitchen/";
    let data = null, plan = null, meal = null, moving = null, editing = {item: null, recipe: null};
    const say = text => { $("kitchenStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const button = (act, id, label, about) => `<button type="button" class="btn btn-sm btn-outline-secondary" data-act="${act}" data-id="${esc(id)}" aria-label="${label}: ${esc(about)}">${label}</button>`;
    const PILLS = {danger: "status-pill status-high", warning: "status-pill status-guarded", success: "status-pill status-low"};
    const badge = (tone, text) => `<span class="${PILLS[tone] || "chip-neutral"}">${esc(text)}</span>`;
    const actions = html => `<span class="ms-auto d-flex flex-wrap gap-1 justify-content-end">${html}</span>`;

    function pantry() {
        const wanted = $("pantryFind").value.trim().toLowerCase();
        const rows = data.pantry.filter(row => !wanted || `${row.name} ${row.place}`.toLowerCase().includes(wanted));
        Alfred.setHTMLIfChanged("pantryList", rows.map(row => {
            const gone = row.quantity === "0", dated = row.days !== null && !gone;
            return `<li class="flex-wrap"><span><strong>${esc(row.name)}</strong>: ${gone ? "none left" : esc(row.text)}
            ${row.low ? badge("warning", "Low") : ""} ${dated && row.days < 0 ? badge("danger", "Past its date") : dated && row.days <= 3 ? badge("warning", "Use soon") : ""} ${row.listed ? badge("secondary", "On your shopping list") : ""}
            <br><small>${[esc(row.place), row.best_before && `Best before ${day(row.best_before)}`, row.opened_on && `Opened ${day(row.opened_on)}`].filter(Boolean).join(" · ")}</small>
            <details><summary class="small">Last changes</summary><small>${row.history.map(move => `${day(move.on)}: ${esc(move.text)}`).join("<br>")}</small></details></span>
            ${actions((row.listed ? "" : button("shop", row.id, "Add to shopping list", row.name)) + button("move", row.id, "Bought or used", row.name) + button("edit-item", row.id, "Change", row.name) + button("remove-item", row.id, "Remove", row.name))}</li>`;
        }).join("") || `<li>${wanted ? "Nothing matches." : "Nothing in your pantry list yet."}</li>`);
    }

    function render(next) {
        data = next;
        pantry();
        $("kitchenAllergies").textContent = data.allergies ? `your card says "${data.allergies}".` : "your card names none.";
        Alfred.setHTMLIfChanged("pantryNames", data.pantry.map(row => `<option value="${esc(row.name)}"></option>`).join(""));
        Alfred.setHTMLIfChanged("recipeList", data.recipes.map(row => `<li class="flex-wrap${row.allergy ? " home-attention-danger" : ""}"><span><strong>${esc(row.name)}</strong>
            ${row.allergy ? badge("danger", "Allergy warning") : ""} ${row.choice ? badge("warning", "Not your food choice") : ""} ${row.missing.length ? "" : row.check.length ? badge("secondary", "Check amounts") : badge("success", "You have everything")}
            <br><small>${[row.allergy && `Allergy, from your emergency card: ${esc(row.allergy)}`, row.choice && `From your food choices in Settings: ${esc(row.choice)}`, row.missing.length && `Missing: ${esc(row.missing.join(", "))}`, row.check.length && `Check: ${esc(row.check.join(", "))}`, row.taste && `Taste ${row.taste} of 5`].filter(Boolean).join(" · ")}</small></span>
            ${actions(button("open", row.id, "Open", row.name) + button("edit-recipe", row.id, "Change", row.name) + button("remove-recipe", row.id, "Remove", row.name))}</li>`).join("") || "<li>No recipes yet.</li>");
        document.dispatchEvent(new CustomEvent("kitchen:read", {detail: data}));  // meals.js shows the week plan and guests from the same list
    }

    const load = async () => { render(await Alfred.fetchJSON(API)); say(""); };

    async function send(action, fields, done, revision = data.revision) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision})}));
            say(done);
            return true;
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
            $("kitchenStatus").scrollIntoView({block: "center"});
            return false;
        }
    }

    // Pantry
    function editItem(row) {
        const form = $("itemForm");
        editing.item = row?.id ?? null;
        form.reset();
        if (row) [...form.elements].forEach(field => { if (field.name) field.value = row[field.name] ?? ""; });
        form.querySelectorAll("[data-new]").forEach(box => { box.hidden = Boolean(row); box.querySelector("input, select").disabled = Boolean(row); });  // the amount of a saved food changes only through Update
        lowUnit();
        $("itemSummary").textContent = row ? `Change ${row.name}` : "Add a food";
        $("itemBox").open = Boolean(row);
        if (row) $("itemName").focus();
    }
    const lowUnit = () => { $("itemLowUnit").textContent = $("itemUnit").selectedOptions[0].textContent; };
    function moveKind() {
        const kind = $("moveKind").value;
        $("moveCauseBox").hidden = kind !== "wasted"; $("moveCause").required = kind === "wasted";
        $("moveBestBox").hidden = kind !== "bought";
        $("moveAmountLabel").textContent = kind === "corrected" ? "How much is there now" : "How much";
    }
    $("itemUnit").addEventListener("change", lowUnit);
    $("moveKind").addEventListener("change", moveKind);
    $("pantryFind").addEventListener("input", pantry);
    $("moveCancel").addEventListener("click", () => { $("moveForm").hidden = true; });
    $("itemForm").addEventListener("submit", async event => {
        event.preventDefault();
        const fields = Object.fromEntries(new FormData(event.target));
        if (editing.item) fields.id = editing.item;
        if (await send("save_item", fields, "Saved.")) editItem(null);
    });
    $("moveForm").addEventListener("submit", async event => {
        event.preventDefault();
        const fields = {...Object.fromEntries(new FormData(event.target)), id: moving};
        if (fields.kind !== "wasted") fields.cause = "";
        if (fields.kind !== "bought") fields.best_before = "";
        if (await send("move_item", fields, "Saved.")) $("moveForm").hidden = true;
    });

    // Recipes
    function addIngredient(row = {}) {
        const box = $("ingredientRow").content.firstElementChild.cloneNode(true);
        box.querySelectorAll("[data-field]").forEach(field => { if (field.type === "checkbox") field.checked = Boolean(row.spice); else if (row[field.dataset.field] !== undefined) field.value = row[field.dataset.field]; });
        $("recipeIngredients").append(box);
        return box;
    }
    function editRecipe(row) {
        const form = $("recipeForm");
        editing.recipe = row?.id ?? null;
        form.reset();
        $("recipeIngredients").replaceChildren();
        if (row) [...form.elements].forEach(field => { if (field.name) field.value = field.name === "steps" ? row.steps.join("\n") : row[field.name] ?? ""; });
        (row?.ingredients ?? [{}, {}, {}]).forEach(item => addIngredient(item));
        $("recipeSummary").textContent = row ? `Change ${row.name}` : "Add a recipe";
        $("recipeBox").open = Boolean(row);
        if (row) $("recipeName").focus();
    }
    $("ingredientAdd").addEventListener("click", () => addIngredient().querySelector("input").focus());
    $("recipeIngredients").addEventListener("click", event => {
        if (!event.target.closest("[data-drop]")) return;
        event.target.closest("[data-ingredient]").remove();
        $("ingredientAdd").focus();
    });
    $("recipeForm").addEventListener("submit", async event => {
        event.preventDefault();
        const fields = Object.fromEntries(new FormData(event.target));
        fields.steps = fields.steps.split("\n").map(line => line.trim()).filter(Boolean);
        fields.ingredients = [...$("recipeIngredients").children].map(box => Object.fromEntries([...box.querySelectorAll("[data-field]")].map(field => [field.dataset.field, field.type === "checkbox" ? field.checked : field.value.trim()])))
            .filter(item => item.name || item.quantity);
        const id = editing.recipe;
        if (id) fields.id = id;
        if (await send("save_recipe", fields, "Recipe saved.")) {
            editRecipe(null);
            if (plan?.id === id) $("recipeView").hidden = true;
        }
    });

    async function open(id, servings = "", planned = null) {
        try { plan = await Alfred.fetchJSON(`${API}?${new URLSearchParams({recipe: id, servings})}`); }
        catch (error) { say(error.message || "The recipe could not be opened."); return false; }
        meal = planned;
        $("viewTitle").textContent = plan.name;
        Alfred.setHTML($("viewAllergy"), (plan.allergy ? `<div class="alert alert-danger" role="alert"><strong>Allergy warning.</strong> Your emergency card names: ${esc(plan.allergy)}. Do not cook this for yourself unless you are sure.</div>` : "")
            + (plan.choice ? `<div class="alert alert-warning" role="alert"><strong>Not your food choice.</strong> Your food choices in Settings exclude: ${esc(plan.choice)}.</div>` : ""));
        $("viewFacts").textContent = [`Written for ${plan.own_servings}`, plan.prep_minutes !== "" && `Preparation ${plan.prep_minutes} min`, plan.cook_minutes !== "" && `Cooking ${plan.cook_minutes} min`,
            `Allergens: ${plan.allergens || "not written"}`, plan.taste && `Taste ${plan.taste} of 5`, plan.notes && `Notes: ${plan.notes}`].filter(Boolean).join(" · ");
        $("scaleServings").value = plan.servings;
        const tone = {have: ["success", "In your pantry"], missing: ["warning", "Missing"], check: ["secondary", "Check"]};
        Alfred.setHTMLIfChanged("viewLines", plan.lines.map(line => `<li><span><strong>${esc(line.name)}</strong>: ${esc(line.text)}${line.why ? `<br><small>${esc(line.why)}</small>` : ""}</span><span class="ms-auto">${badge(...tone[line.state])}</span></li>`).join(""));
        Alfred.setHTMLIfChanged("viewSteps", plan.steps.map(step => `<li>${esc(step)}</li>`).join("") || "<li>No steps written.</li>");
        $("viewShop").hidden = !plan.lines.some(line => line.state === "missing");
        Alfred.setHTMLIfChanged("cookedList", plan.take.map(row => `<div class="col-md-4"><label class="form-label" for="take-${esc(row.id)}">${esc(row.name)}, ${esc(row.unit)}</label>
            <input class="form-control" id="take-${esc(row.id)}" data-take="${esc(row.id)}" inputmode="decimal" value="${esc(row.amount)}"><small>${esc(row.left)} there now</small></div>`).join("") || '<p class="col-12 mb-0">None of these ingredients is in your pantry list.</p>');
        $("cookedForm").querySelector("[type=submit]").disabled = !plan.take.length && !meal;
        $("cookedForm").hidden = true;
        $("recipeView").hidden = false;
        return true;
    }
    $("scaleForm").addEventListener("submit", event => { event.preventDefault(); open(plan.id, $("scaleServings").value); });
    $("shopMissing").addEventListener("click", () => send("shop", {names: [...new Set(plan.lines.filter(line => line.state === "missing").map(line => line.name))]}, "Added to your shopping list."));
    $("cookedOpen").addEventListener("click", async () => {
        if (!await open(plan.id, plan.servings, meal)) return;  // read again: the pantry may have changed since the recipe was opened
        $("cookedForm").hidden = false;
        $("cookedForm").querySelector("input, button").focus();
    });
    $("cookedCancel").addEventListener("click", () => { $("cookedForm").hidden = true; });
    $("cookedForm").addEventListener("submit", async event => {
        event.preventDefault();
        const take = [...document.querySelectorAll("[data-take]")].filter(field => field.value.trim()).map(field => ({id: field.dataset.take, amount: field.value.trim()}));
        if (await send("cooked", {recipe: plan.id, take, ...(meal && {meal})}, take.length ? "Taken out of your pantry." : "Marked as cooked.", plan.revision)) await open(plan.id, plan.servings);
    });

    document.addEventListener("click", async event => {
        const target = event.target.closest("[data-act]");
        if (!target || !data || !target.closest("#pantryList, #recipeList")) return;
        const {act, id} = target.dataset, row = [...data.pantry, ...data.recipes].find(item => item.id === id);
        if (!row) return;
        if (act === "shop") send("shop", {names: [row.name]}, `${row.name} is on your shopping list.`);
        else if (act === "move") {
            moving = id;
            $("moveForm").reset(); $("moveUnit").value = row.unit; moveKind();
            $("moveTitle").textContent = `${row.name}: ${row.text} now`;
            $("moveForm").hidden = false; $("moveKind").focus();
        } else if (act === "edit-item") editItem(row);
        else if (act === "edit-recipe") editRecipe(row);
        else if (act === "open") { if (await open(id)) $("viewTitle").focus(); }
        else if (target.dataset.sure) {
            if (await send(act.replace("-", "_"), {id}, "Removed.")) { if (plan?.id === id) $("recipeView").hidden = true; if (moving === id) $("moveForm").hidden = true; }
        } else { target.dataset.sure = "1"; target.textContent = "Really remove?"; target.setAttribute("aria-label", `Really remove ${row.name}?`); }
    });

    window.Kitchen = {send, open, say, badge, button, day};
    editItem(null); editRecipe(null);
    load().catch(error => say(error.message || "Your kitchen could not be opened."));
    window.addEventListener("pageshow", event => { if (event.persisted) load().catch(error => say(error.message)); });  // Back shows the kept page: read the list again
});
