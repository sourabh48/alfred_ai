let bikeServiceCostChart;
let bikeServiceMixChart;
let bikeServiceIssueChart;
let bikeMileageChart;
let bikeCatalogMakeTimer;
let bikeCatalogFetchToken = 0;
const BIKE_CATALOG_INTERACTION_HOLD_MS = 7000;

const bikeState = {
    profiles: [],
    catalog: [],
    catalogManufacturers: [],
    catalogRequestKey: "",
    editingProfileId: null,
    catalogInteractionUntil: 0,
    serverDate: null,
};

document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("bikeServiceRoot")) {
        return;
    }

    document.getElementById("bikeProfileForm").addEventListener("submit", submitBikeProfile);
    installBikeProfileFormGuards();
    document.getElementById("bikeProfileCancel").addEventListener("click", resetBikeProfileForm);
    document.getElementById("bikeCatalogMakeSelect").addEventListener("input", event => {
        lockBikeCatalogInteraction();
        scheduleBikeCatalogHydration(event);
    });
    document.getElementById("bikeCatalogMakeSelect").addEventListener("change", () => {
        lockBikeCatalogInteraction();
        hydrateBikeCatalog();
    });
    document.getElementById("bikeCatalogSelect").addEventListener("change", syncCatalogIntoProfileForm);
    document.getElementById("bikeProfileVehicleType").addEventListener("change", () => {
        lockBikeCatalogInteraction();
        hydrateBikeCatalogManufacturers();
    });
    document.getElementById("bikeServiceImportForm").addEventListener("submit", submitBikeServiceImport);
    document.getElementById("bikeServiceRecordForm").addEventListener("submit", submitBikeServiceRecord);
    document.getElementById("bikeRefillForm").addEventListener("submit", submitBikeRefill);
    const refillDate = document.getElementById("bikeRefillDate");
    refillDate.addEventListener("input", () => { refillDate.dataset.edited = "true"; });
    document.getElementById("bikeIssueForm").addEventListener("submit", submitBikeIssue);
    document.getElementById("bikeDocumentForm").addEventListener("submit", submitBikeDocumentUpload);
    document.getElementById("bikeConditionForm").addEventListener("submit", submitBikeCondition);
    ["bikeServiceProfile", "bikeConditionProfile", "bikeIssueProfile", "bikeRefillProfile"].forEach(id => {
        document.getElementById(id).addEventListener("change", syncSelectedProfileIntoForms);
    });

    setBikeServiceDefaults();
    loadBikeServiceDashboard();
    Alfred.enableLiveRefresh("bike-service-live", loadBikeServiceDashboard, { rootId: "bikeServiceRoot", interactionHoldMs: 4500 });
});

function loadBikeServiceDashboard(options = {}) {
    return Alfred.fetchJSON("/api/mobility/bike-service-dashboard/")
        .then(data => {
            bikeState.serverDate = data.current_date || bikeState.serverDate;
            const refillDate = document.getElementById("bikeRefillDate");
            if (bikeState.serverDate && !refillDate.dataset.edited) refillDate.value = bikeState.serverDate;
            const selectedMake = document.getElementById("bikeCatalogMakeSelect")?.value || "";
            const catalogLocked = isBikeCatalogInteractionActive();
            const profileEditorLocked = isBikeProfileEditorDirty();
            const summary = data.summary || {};
            const profile = data.bike_profile || {};
            bikeState.profiles = data.bike_profiles || [];
            bikeState.catalogManufacturers = data.bike_catalog_manufacturers || bikeState.catalogManufacturers || [];
            showBikeServiceAlert("", "secondary");
            renderBikeServiceHero(summary, Boolean(profile.bike_name));
            renderBikeServiceSummary(summary, Boolean(profile.bike_name));
            renderBikeProfileList(bikeState.profiles);
            renderBikeProfile(profile);
            renderBikeMileageInsights(summary, profile);
            renderBikeCompliance(data.document_compliance || []);
            renderServiceHistorySummary(data.service_history_summary || {});
            renderRouteWearPanel(data.route_wear || {});
            renderPartInsights(data.part_insights || []);
            renderBikeServiceTasks(data.pending_tasks || []);
            renderBikeServiceObservations(data.observations || [], data.suggestions || []);
            renderBikeServiceBrief(data.service_center_brief || {});
            renderBikeServiceLogs(data.bike_services || []);
            renderBikeRefills(data.bike_refills || []);
            renderBikeIssues(data.bike_issues || []);
            renderBikeDocuments(data.bike_documents || []);
            renderBikeConditions(data.bike_conditions || []);
            if (!catalogLocked) {
                hydrateBikeCatalogManufacturers(selectedMake, "", { hydrateModels: false });
            }
            hydrateBikeProfileSelectors();
            hydrateTravelPlanOptions(data.travel_plans || []);
            if (!options.live && !profileEditorLocked) {
                syncBikeProfileEditor();
            }
            renderBikeCharts(data.charts || {}, summary.benchmark_is_estimate);
        })
        .catch(error => showBikeServiceAlert(error.message, "danger"));
}

function renderBikeServiceHero(summary, hasVehicle) {
    const nextValue = document.getElementById("bikeServiceNextValue");
    const nextMeta = document.getElementById("bikeServiceNextMeta");
    Alfred.setTextIfChanged(nextValue, summary.next_service_date ? Alfred.formatDate(summary.next_service_date) : "No due date");
    Alfred.setTextIfChanged(nextMeta, summary.next_service_km
        ? `Or at ${Alfred.formatNumber(summary.next_service_km, 0)} km`
        : "Add your last service, or upload its bill, to see when the next one is due.");
    if (!hasVehicle) {
        Alfred.setTextIfChanged("bikeServiceProjectionMeta", "");
        Alfred.setTextIfChanged(nextMeta, "Add your vehicle under Setup to see when its next service is due and what it may cost.");
        return;
    }
    const projectedCost = summary.projected_next_service_cost || 0;
    const adjustedCost = summary.route_adjusted_service_cost || projectedCost;
    const routeBuffer = summary.route_service_buffer || 0;
    Alfred.setTextIfChanged(
        "bikeServiceProjectionMeta",
        `It may cost about ${Alfred.formatCurrency(projectedCost)}${routeBuffer && adjustedCost !== projectedCost ? `, or ${Alfred.formatCurrency(adjustedCost)} with the rough roads you ride` : ""}. An estimate, not a quote.`
    );
}

function counted(count, one, many = `${one}s`) {
    return `${Alfred.formatNumber(count || 0, 0)} ${Number(count || 0) === 1 ? one : many}`;
}

function renderBikeServiceSummary(summary, hasVehicle) {
    if (!hasVehicle) {
        Alfred.setHTMLIfChanged("bikeServiceSummaryCards", "");  // no vehicle yet: the figures would be about nothing
        return;
    }
    const actual = Number(summary.average_actual_mileage_kmpl || 0);
    const expected = Number(summary.expected_mileage_kmpl || 0);
    const expectedLabel = summary.benchmark_is_estimate ? "typical for this kind of vehicle, not its own figure" : "expected";
    const papers = [[summary.expired_documents, "expired"], [summary.expiring_documents, "ending soon"], [summary.missing_required_documents, "missing"]]
        .filter(([count]) => Number(count || 0)).map(([count, label]) => `${count} ${label}`);
    const cards = [
        ["Papers", papers.length ? papers[0] : "All in order", papers.slice(1).join(", ") || (papers.length ? "See the Documents tab." : "Insurance, PUC and registration are valid.")],
        ["Open problems", Alfred.formatNumber(summary.open_faults || 0, 0), Number(summary.critical_faults || 0) ? `${summary.critical_faults} serious` : "None serious"],
        ["Mileage", actual || expected ? `${Alfred.formatNumber(actual || expected, 1)} km/l` : "Not known yet",
            actual && expected ? `${Alfred.formatNumber(expected, 1)} km/l is ${expectedLabel}. From ${counted(summary.refill_count, "refill")}.` : (expected ? `The ${expectedLabel} figure. Add refills to see your own.` : "Add refills to see your own.")],
        ["Spent on service", Alfred.formatCurrency(summary.total_service_cost || 0), `${counted(summary.service_count, "service")}, ${Alfred.formatCurrency(summary.annual_service_cost || 0)} this year`],
    ];
    Alfred.setHTMLIfChanged("bikeServiceSummaryCards", cards.map(card => `
        <article class="surface-card">
            <p class="metric-kicker">${card[0]}</p>
            <p class="metric-value">${card[1]}</p>
            <p class="metric-caption mb-0">${card[2]}</p>
        </article>
    `).join(""));
}

function renderBikeProfileList(items) {
    const target = document.getElementById("bikeProfileList");
    Alfred.setHTMLIfChanged(target, items.length ? items.map(item => `
        <div class="mini-card vehicle-mini-card ${bikeState.editingProfileId === item.id ? "is-editing" : ""}">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.display_name)} ${item.is_primary ? `<span class="muted small">main vehicle</span>` : ""}${bikeState.editingProfileId === item.id ? ` <span class="muted small">editing</span>` : ""}</div>
                    <div class="muted small">${[item.vehicle_type_label || "Vehicle", item.make, humanizeToken(item.bike_class)].filter(Boolean).map(Alfred.escapeHtml).join(" · ")}</div>
                    <div class="muted small">${item.vehicle_number ? Alfred.escapeHtml(item.vehicle_number) : "No registration number"}${item.expected_mileage_kmpl ? ` · ${Alfred.formatNumber(item.expected_mileage_kmpl, 1)} km/l` : ""}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.usage_pattern_label || "Personal")}${item.estimated_market_value ? ` · worth about ${Alfred.formatCurrency(item.estimated_market_value, item.value_currency || "INR")}` : ""}</div>
                </div>
                <div class="list-actions">
                    <button class="btn btn-sm btn-outline-primary" type="button" data-do="editBikeProfile" data-id="${item.id}" aria-label="Edit vehicle ${Alfred.escapeHtml(item.display_name)}">Edit</button>
                    <button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteBikeProfile" data-id="${item.id}" aria-label="Delete vehicle ${Alfred.escapeHtml(item.display_name)}">Delete</button>
                </div>
            </div>
        </div>
    `).join("") : `<div class="empty-state">No vehicle yet. Fill in the form and press Save vehicle.</div>`);
}

function renderBikeProfile(profile) {
    const target = document.getElementById("bikeProfilePanel");
    if (!profile.bike_name) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">Save a vehicle and its details show here.</div>`);
        return;
    }
    const mods = profile.performance_modifications || [];
    const maintenanceGuidance = profile.maintenance_guidance || [];
    const custom = profile.verification_status_code === "custom";
    const paper = (status, expiry) => [status || "Missing", expiry ? `${status === "Expired" ? "ended" : "ends"} ${Alfred.formatDate(expiry)}` : "No end date saved"];
    // Only what is recorded: a row of "not saved" lines says nothing.
    const rows = [
        ["Vehicle", profile.bike_name, [profile.make, profile.model_name, profile.variant].filter(Boolean).join(" ")],
        ["Details from", custom ? "What you typed" : (profile.verification_status_label || ""), custom ? "Custom / Unverified: the model is not in ALFRED's list" : (profile.official_source_name || "")],
        ["Registration number", profile.vehicle_number || profile.registration_number, ""],
        ["Used for", profile.usage_pattern_label || "", profile.monthly_income_support ? `Earns or saves ${Alfred.formatCurrency(profile.monthly_income_support, profile.income_support_currency || "INR")} a month` : ""],
        ["Engine and fuel", [profile.engine_cc ? `${Alfred.formatNumber(profile.engine_cc, 0)} cc` : "", profile.fuel_type ? humanizeToken(profile.fuel_type) : ""].filter(Boolean).join(", "), profile.fuel_tank_capacity_l ? `${Alfred.formatNumber(profile.fuel_tank_capacity_l, 1)} litre tank` : ""],
        // An unmatched vehicle's figures may be class defaults, not its own specification.
        ["Expected mileage", profile.expected_mileage_kmpl ? `${Alfred.formatNumber(profile.expected_mileage_kmpl, 1)} km/l` : "", custom ? "Class estimate unless you entered it; not a model specification" : ""],
        ["Range on a full tank", profile.estimated_range_km ? `${Alfred.formatNumber(profile.estimated_range_km, 0)} km` : "", ""],
        ["Service every", profile.service_interval_km ? `${Alfred.formatNumber(profile.service_interval_km, 0)} km` : "", ""],
        ["Insurance", ...paper(profile.insurance_status, profile.insurance_expiry)],
        ["PUC", ...paper(profile.puc_status, profile.puc_expiry)],
        ["Condition", profile.condition_score ? `${Alfred.formatNumber(profile.condition_score, 0)} out of 100` : "Not checked yet", profile.condition_score ? profile.condition_status : "Add a condition check under Service"],
        ["Worth today", profile.estimated_market_value ? Alfred.formatCurrency(profile.estimated_market_value, profile.value_currency || "INR") : "", ""],
    ].filter(([, value]) => value);
    const notes = [profile.condition_assessment, mods.length ? `Changes found in your service notes: ${mods.join(", ")}. ${profile.modification_impact_note || ""}` : ""].filter(Boolean);

    Alfred.setHTMLIfChanged(target, `
        ${renderFacts(rows)}
        ${notes.map(note => `<p class="muted small mb-0">${Alfred.escapeHtml(note)}</p>`).join("")}
        ${maintenanceGuidance.length ? `<h3 class="h6 mt-3">What the maker advises</h3>${maintenanceGuidance.map(item => `<p class="muted small mb-1"><strong>${Alfred.escapeHtml(item.label || "")}:</strong> ${Alfred.escapeHtml(item.interval || "")}. ${Alfred.escapeHtml(item.note || "")}</p>`).join("")}` : ""}
        ${profile.official_source_url ? `<p class="small mb-0"><a class="proof-link" href="${Alfred.safeHref(profile.official_source_url)}" target="_blank" rel="noopener">${Alfred.escapeHtml(profile.official_source_name || "Maker's page")}</a></p>` : ""}
    `);
}

function renderBikeMileageInsights(summary, profile) {
    const target = document.getElementById("bikeMileageInsightPanel");
    const actual = summary.average_actual_mileage_kmpl;
    const expected = summary.expected_mileage_kmpl;
    const kmpl = value => `${Alfred.formatNumber(value, 1)} km/l`;
    const rows = [
        ["Your average", actual ? kmpl(actual) : "Not known yet", counted(summary.refill_count, "refill")],
        ["Last refill", summary.latest_actual_mileage_kmpl ? kmpl(summary.latest_actual_mileage_kmpl) : "", ""],
        ["Expected", expected ? kmpl(expected) : "", summary.benchmark_is_estimate ? "A typical value for this kind of vehicle, not an official one" : (profile.official_source_name || "The figure you saved")],
        ["Spent on fuel", Number(summary.fuel_cost_total) ? Alfred.formatCurrency(summary.fuel_cost_total) : "", "From the refills you added"],
        ["Range on a full tank", summary.estimated_range_km ? `${Alfred.formatNumber(summary.estimated_range_km, 0)} km` : "", ""],
    ].filter(([, value]) => value);
    Alfred.setHTMLIfChanged(target, `
        ${renderFacts(rows)}
        <p class="muted small mb-0">${actual && expected ? Alfred.escapeHtml(mileageComparisonNarrative(actual, expected, summary.benchmark_is_estimate)) : "Add a refill each time you fill up and ALFRED compares your real mileage with the expected figure."}</p>
        ${profile.official_source_url ? `<p class="small mb-0"><a class="proof-link" href="${Alfred.safeHref(profile.official_source_url)}" target="_blank" rel="noopener">${Alfred.escapeHtml(profile.official_source_name || "Where the expected figure comes from")}</a></p>` : ""}
    `);
}

function mileageComparisonNarrative(actualMileage, optimalMileage, estimated = false) {
    const delta = Number(actualMileage || 0) - Number(optimalMileage || 0);
    const gap = `${Alfred.formatNumber(Math.abs(delta), 1)} km/l`;
    if (estimated && Math.abs(delta) >= 3) {
        // A class estimate is not this vehicle's figure, so a gap from it says nothing about a fault.
        return `You get ${gap} ${delta < 0 ? "less" : "more"} than the expected figure, but that figure is only a typical value. Enter your vehicle's own one under Setup to compare properly.`;
    }
    if (delta <= -5) {
        return `You get ${gap} less than expected. Check tyre pressure, the chain, the load you carry and when it was last serviced.`;
    }
    if (delta < 0) {
        return `You get ${gap} less than expected. A few more refills will show whether it lasts.`;
    }
    if (delta >= 3) {
        return `You get ${gap} more than expected.`;
    }
    return "Your mileage is about what is expected.";
}

function renderBikeCompliance(items) {
    const target = document.getElementById("bikeComplianceList");
    Alfred.setHTMLIfChanged(target, items.length ? items.map(item => `
        <div class="mini-card timeline-card">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.label)}</div>
                    <div class="muted small">${item.document_number ? Alfred.escapeHtml(item.document_number) : "Number not saved"}</div>
                    <div class="muted small">${item.expiry_date ? `Ends ${Alfred.formatDate(item.expiry_date)}` : "No end date saved"}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(item.note || "")}</div>
                </div>
                <span class="status-pill ${documentStatusTone(item.status)}">${Alfred.escapeHtml(item.status_label || item.status || "Unknown")}</span>
            </div>
        </div>
    `).join("") : `<div class="empty-state">No papers yet. Add your insurance, PUC and registration below.</div>`);
}

function renderServiceHistorySummary(summary) {
    const centres = (summary.recurring_centers || []).join(", ");
    Alfred.setHTMLIfChanged("bikeServiceHistorySummary", renderFacts([
        ["Services", Alfred.formatNumber(summary.total_service_logs || 0, 0), `${Alfred.formatNumber(summary.imported_service_bills || 0, 0)} read from bills, ${Alfred.formatNumber(summary.manual_service_logs || 0, 0)} typed in`],
        ["Average cost", summary.total_service_logs ? Alfred.formatCurrency(summary.average_service_cost || 0) : "", ""],
        ["Usual workshop", centres, ""],
        ["Refills", Alfred.formatNumber(summary.fuel_refill_count || 0, 0), ""],
        ["Papers", Alfred.formatNumber(summary.document_count || 0, 0), ""],
        ["Condition checks", Alfred.formatNumber(summary.condition_snapshot_count || 0, 0), ""],
    ].filter(([, value]) => value)));
}

function renderRouteWearPanel(routeWear) {
    const target = document.getElementById("bikeRouteWearPanel");
    if (!target) {
        return;
    }

    const signals = routeWear.signals || {};
    const componentPressure = routeWear.component_pressure || [];
    const routeGuidance = routeWear.maintenance_guidance || {};
    const routeActions = routeGuidance.actions || [];
    const costFactors = routeWear.service_cost_guidance?.cost_factors || routeGuidance.cost_factors || [];
    const evidence = routeWear.evidence || [];
    const hasRouteLogs = Number(routeWear.recent_distance_km || 0) > 0 || Number(signals.recent_trip_count || 0) > 0;
    if (!hasRouteLogs) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">Add notes to a trip in Travel (rough road, rain, hills) and ALFRED works out what wears sooner.</div>`);
        return;
    }
    const roads = [["rough road", signals.rough_route_logs], ["hills", signals.hill_route_logs], ["rain", signals.rain_route_logs], ["dust", signals.dust_route_logs],
        ["highway", signals.highway_route_logs], ["city traffic", signals.city_stop_go_logs], ["heavy load", signals.loaded_route_logs]].filter(([, count]) => Number(count || 0)).map(([label]) => label);
    const rows = [
        ["Wear", humanizeToken(routeWear.wear_status || "low"), routeWear.wear_index != null ? `${Alfred.formatNumber(routeWear.wear_index, 0)} out of 100` : ""],
        ["Last 90 days", `${Alfred.formatNumber(routeWear.recent_distance_km || 0, 0)} km`, `${counted(signals.recent_trip_count, "trip note")}${roads.length ? `: ${roads.join(", ")}` : ""}`],
        ["Next service, with this wear", Alfred.formatCurrency(routeWear.route_adjusted_service_cost || 0), `Set aside ${Alfred.formatCurrency(routeWear.suggested_service_buffer || 0)} more than usual`],
        ["Better service every", routeGuidance.recommended_interval_km ? `${Alfred.formatNumber(routeGuidance.recommended_interval_km, 0)} km` : "", ""],
    ].filter(([, value]) => value);
    const componentCards = componentPressure.length
        ? componentPressure.map(item => `
            <div class="mini-card timeline-card">
                <div class="d-flex justify-content-between gap-3 align-items-start">
                    <div>
                        <div class="fw-semibold">${Alfred.escapeHtml(item.component || "")}</div>
                        <div class="muted small mt-2">${Alfred.escapeHtml(item.reason || "")}</div>
                    </div>
                    <span class="status-pill ${routeWearTone(item.pressure)}">${Alfred.escapeHtml(humanizeToken(item.pressure || "watch"))}</span>
                </div>
            </div>
        `).join("")
        : "";
    const actionCards = routeActions.length
        ? routeActions.map(action => `
            <div class="mini-card timeline-card">
                <div class="d-flex justify-content-between gap-3 align-items-start">
                    <div>
                        <div class="fw-semibold">${Alfred.escapeHtml(action.label || "")}</div>
                        <div class="muted small mt-2">${Alfred.escapeHtml(action.note || "")}</div>
                        <div class="muted small mt-2">${Alfred.escapeHtml((action.components || []).join(", "))}</div>
                        ${action.evidence ? `<div class="muted small mt-2">${Alfred.escapeHtml(action.evidence)}</div>` : ""}
                    </div>
                    <div class="text-end" style="min-width: 120px;">
                        <span class="status-pill ${routeWearTone(action.priority)}">${Alfred.escapeHtml(humanizeToken(action.priority || "watch"))}</span>
                        <div class="muted small mt-2">${action.next_check_km ? `${Alfred.formatNumber(action.next_check_km, 0)} km check` : ""}</div>
                        <div class="muted small">${action.estimated_cost_range ? `About ${Alfred.formatCurrency(action.estimated_cost_range.min || 0)} to ${Alfred.formatCurrency(action.estimated_cost_range.max || 0)}` : ""}</div>
                    </div>
                </div>
            </div>
        `).join("")
        : "";
    const costFactorLine = costFactors.length
        ? `<p class="muted small mb-0">What adds to the cost: ${costFactors.map(item => `${Alfred.escapeHtml(item.label || item.key || "Route")} ${Alfred.formatCurrency(item.estimated_pressure_cost || 0)}`).join(", ")}</p>`
        : "";
    const evidenceList = evidence.length
        ? evidence.map(item => `<div class="muted small">${Alfred.escapeHtml(item)}</div>`).join("")
        : "";

    Alfred.setHTMLIfChanged(target, `
        ${renderFacts(rows)}
        ${routeWear.recommendation ? `<p class="mb-0">${Alfred.escapeHtml(routeWear.recommendation)}</p>` : ""}
        ${costFactorLine}
        ${actionCards}
        ${componentCards}
        ${evidenceList ? `<details class="small"><summary>What this is based on</summary>${evidenceList}</details>` : ""}
    `);
}

function renderPartInsights(items) {
    const target = document.getElementById("bikePartImpactBoard");
    if (!items.length) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">Nothing yet. Add a service bill or report a problem, and the parts it touched show here.</div>`);
        return;
    }

    Alfred.setHTMLIfChanged(target, items.map(item => `
        <div class="mini-card timeline-card">
            <div class="d-flex justify-content-between align-items-start gap-3 mb-2">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.label)}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.impact_area || "")}</div>
                </div>
                <span class="status-pill ${partStatusTone(item.status)}">${Alfred.escapeHtml(item.status_label || item.status || "Watch")}</span>
            </div>
            <div class="muted small mb-2">${Alfred.escapeHtml(item.performance_effect || "")}</div>
            <div class="chip-row mb-2">
                <span class="chip-neutral">${item.last_service_date ? `Last done ${Alfred.formatDate(item.last_service_date)}` : "Not serviced yet"}</span>
                ${item.km_since_service != null ? `<span class="chip-neutral">${Alfred.formatNumber(item.km_since_service, 0)} km ago</span>` : ""}
                ${Number(item.issue_count || 0) ? `<span class="chip-neutral">${counted(item.issue_count, "problem")} reported</span>` : ""}
            </div>
            <div class="muted small mt-2"><strong>What to do:</strong> ${Alfred.escapeHtml(item.recommended_action || "")}</div>
            ${item.window_basis ? `<div class="muted small mt-1">${Alfred.escapeHtml(item.window_basis)}</div>` : ""}
            ${(item.evidence || []).length ? `<details class="small mt-2"><summary>What this is based on</summary>${item.evidence.map(entry => `<div class="muted">${Alfred.escapeHtml(entry)}</div>`).join("")}</details>` : ""}
        </div>
    `).join(""));
}

function renderBikeDocuments(items) {
    const target = document.getElementById("bikeDocumentList");
    Alfred.setHTMLIfChanged(target, items.length ? items.map(item => `
        <div class="mini-card timeline-card">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.document_type_label)} <span class="muted small">${Alfred.escapeHtml(item.bike_name)}</span></div>
                    <div class="muted small">${Alfred.escapeHtml(item.issuer || "Issuer not found")}${item.document_number ? ` · ${Alfred.escapeHtml(item.document_number)}` : ""}</div>
                    <div class="muted small">${item.issue_date ? `Issued ${Alfred.formatDate(item.issue_date)}` : "Issue date not found"}${item.expiry_date ? ` · ends ${Alfred.formatDate(item.expiry_date)}` : ""}</div>
                    <div class="muted small">${Alfred.escapeHtml(item.verification_status_label)}</div>
                    ${item.parser_notes ? `<div class="muted small mt-2">${Alfred.escapeHtml(item.parser_notes)}</div>` : ""}
                    ${item.document_url ? `<div class="mt-2"><a class="proof-link" href="${item.document_url}" target="_blank" rel="noopener">Open document</a></div>` : ""}
                </div>
                <div class="text-end">
                    ${item.premium_amount ? `<strong>${Alfred.formatCurrency(item.premium_amount)}</strong><div class="muted small">Amount</div>` : ""}
                    <div class="mt-2"><button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteBikeDocument" data-id="${item.id}" aria-label="Delete vehicle document from ${Alfred.escapeHtml(item.issuer || "unknown issuer")}">Delete</button></div>
                </div>
            </div>
        </div>
    `).join("") : `<div class="empty-state">No papers added yet.</div>`);
}

function renderBikeRefills(items) {
    const target = document.getElementById("bikeRefillList");
    Alfred.setHTMLIfChanged(target, items.length ? items.map(item => `
        <div class="mini-card timeline-card">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div style="min-width: 0; overflow-wrap: anywhere;">
                    <div class="fw-semibold">${Alfred.escapeHtml(item.bike_name)} <span class="muted small">${Alfred.formatDate(item.refill_date)}</span></div>
                    <div class="muted small">${[item.trip_meter_km ? `${Alfred.formatNumber(item.trip_meter_km, 1)} km` : "", `${Alfred.formatNumber(item.fuel_liters || 0, 2)} litres${item.is_full_tank ? ", full tank" : ""}`, item.odometer_km ? `odometer ${Alfred.formatNumber(item.odometer_km, 0)} km` : ""].filter(Boolean).join(" · ")}</div>
                    <div class="muted small">${[item.actual_mileage_kmpl ? `${Alfred.formatNumber(item.actual_mileage_kmpl, 1)} km/l` : "Mileage not known", item.fuel_price_per_liter ? `${Alfred.formatCurrency(item.fuel_price_per_liter)} a litre` : ""].filter(Boolean).join(" · ")}</div>
                    ${item.station_name ? `<div class="muted small">${Alfred.escapeHtml(item.station_name)}</div>` : ""}
                    ${item.notes ? `<div class="muted small mt-2">${Alfred.escapeHtml(item.notes)}</div>` : ""}
                </div>
                <div class="text-end flex-shrink-0">
                    <strong>${Alfred.formatCurrency(item.total_cost || 0, item.currency || "INR")}</strong>
                    <div class="mt-2"><button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteBikeRefill" data-id="${item.id}" aria-label="Delete fuel refill on ${Alfred.formatDate(item.refill_date)}">Delete</button></div>
                </div>
            </div>
        </div>
    `).join("") : `<div class="empty-state">No refills yet. Add one under Fuel each time you fill up.</div>`);
}

function renderBikeConditions(items) {
    const target = document.getElementById("bikeConditionList");
    Alfred.setHTMLIfChanged(target, items.length ? items.map(item => `
        <div class="mini-card timeline-card">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.bike_name)} <span class="muted small">${Alfred.escapeHtml(item.overall_status_label)}</span></div>
                    <div class="muted small">${formatMaybeDateTime(item.captured_at)}${item.odometer_km ? ` · ${Alfred.formatNumber(item.odometer_km, 0)} km` : ""}</div>
                    <div class="chip-row mt-2">
                        <span class="chip-neutral">Engine ${Alfred.escapeHtml(item.engine_status_label)}</span>
                        <span class="chip-neutral">Brakes ${Alfred.escapeHtml(item.brake_status_label)}</span>
                        <span class="chip-neutral">Tyres ${Alfred.escapeHtml(item.tyre_status_label)}</span>
                    </div>
                    ${item.ai_assessment ? `<div class="muted small mt-2">${Alfred.escapeHtml(item.ai_assessment)}</div>` : ""}
                </div>
                <div class="text-end">
                    <strong>${Alfred.formatNumber(item.overall_score || 0, 0)}/100</strong>
                    <div class="mt-2"><button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteBikeCondition" data-id="${item.id}" aria-label="Delete condition check from ${formatMaybeDateTime(item.captured_at)}">Delete</button></div>
                </div>
            </div>
        </div>
    `).join("") : `<div class="empty-state">No condition checks yet. Add one under Service.</div>`);
}

function renderBikeServiceTasks(tasks) {
    const target = document.getElementById("bikeServiceTasks");
    Alfred.setHTMLIfChanged(target, tasks.length ? tasks.map(task => `
        <div class="mini-card timeline-card">
            <div class="d-flex justify-content-between gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(task.title)}</div>
                    <div class="muted small">${Alfred.escapeHtml(task.note || "")}</div>
                </div>
                <div class="text-end text-nowrap">
                    <span class="status-pill ${statusTone(task.priority)}">${{critical: "Now", high: "Soon"}[task.priority] || "Later"}</span>
                    ${task.due_at ? `<div class="muted small mt-2">${formatMaybeDateTime(task.due_at)}</div>` : ""}
                </div>
            </div>
        </div>
    `).join("") : `<div class="empty-state">Nothing is due. Renewals, services and problems you report show here.</div>`);
}

function renderBikeServiceObservations(observations, suggestions) {
    const target = document.getElementById("bikeServiceObservations");
    const items = observations.concat(suggestions).slice(0, 6);
    Alfred.setHTMLIfChanged(target, items.length ? items.map(item => `<div class="detail-item">${Alfred.escapeHtml(item)}</div>`).join("") : `<div class="empty-state">Nothing to point out yet.</div>`);
}

function renderBikeServiceBrief(brief) {
    const target = document.getElementById("bikeServiceBrief");
    const points = brief.talking_points || [];
    Alfred.setHTMLIfChanged(target, `
        ${brief.opening ? `<div class="detail-item">“${Alfred.escapeHtml(brief.opening)}”</div>` : ""}
        <div class="detail-item">
            <div class="fw-semibold mb-2">What to tell them</div>
            ${points.length ? points.map(point => `<div class="muted small mb-2">${Alfred.escapeHtml(point)}</div>`).join("") : `<div class="muted">No problems reported. A normal service is all they need to hear about.</div>`}
            ${brief.projected_total > 0 ? `<div class="fw-semibold">These faults may cost about ${Alfred.formatCurrency(brief.projected_total)}</div>` : ""}
        </div>
    `);
}

function renderBikeServiceLogs(items) {
    const target = document.getElementById("bikeServiceLogList");
    Alfred.setHTMLIfChanged(target, items.length ? items.map(item => `
        <div class="mini-card timeline-card">
            <div class="d-flex justify-content-between gap-3">
                <div style="min-width: 0; overflow-wrap: anywhere;">
                    <div class="fw-semibold">${Alfred.escapeHtml(item.bike_name)} <span class="muted small">${Alfred.escapeHtml(item.service_type_label)}</span></div>
                    <div class="muted small">${Alfred.formatDate(item.service_date)} · ${Alfred.formatNumber(item.odometer_km, 0)} km${item.service_center ? ` · ${Alfred.escapeHtml(item.service_center)}` : ""}</div>
                    <div class="muted small">${item.next_service_date ? `Next ${Alfred.formatDate(item.next_service_date)}` : "No next date"}${item.next_service_km ? ` or ${Alfred.formatNumber(item.next_service_km, 0)} km` : ""}</div>
                    ${item.source_document_name ? `<div class="muted small">From ${Alfred.escapeHtml(item.source_document_name)}</div>` : ""}
                    ${item.extracted_work_summary ? `<div class="muted small mt-2">${Alfred.escapeHtml(item.extracted_work_summary)}</div>` : ""}
                    ${item.notes ? `<div class="muted small mt-2">${Alfred.escapeHtml(item.notes)}</div>` : ""}
                </div>
                <div class="text-end flex-shrink-0">
                    <strong>${item.parsed_payload?.cost_held_for_review ? "Cost awaiting review" : Alfred.formatCurrency(item.cost || 0, item.currency || "INR")}</strong>
                    <div class="mt-2"><button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteBikeServiceRecord" data-id="${item.id}" aria-label="Delete ${Alfred.escapeHtml(item.service_type_label)} service on ${Alfred.formatDate(item.service_date)}">Delete</button></div>
                </div>
            </div>
        </div>
    `).join("") : `<div class="empty-state">No services yet. Add one under Service.</div>`);
}

function renderBikeIssues(items) {
    const target = document.getElementById("bikeIssueBoard");
    Alfred.setHTMLIfChanged(target, items.length ? items.map(item => `
        <div class="mini-card timeline-card">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.title)}</div>
                    <div class="chip-row mt-2">
                        <span class="chip-neutral">${Alfred.escapeHtml(item.system_label)}</span>
                        <span class="chip-neutral">${Alfred.escapeHtml(item.status_label)}</span>
                        <span class="chip-neutral">${Alfred.escapeHtml(item.severity_label)}</span>
                    </div>
                    <div class="muted small mt-2">${formatMaybeDateTime(item.reported_at)}${item.next_action_at ? ` · next step ${formatMaybeDateTime(item.next_action_at)}` : ""}</div>
                    <div class="muted small mt-2"><strong>What happens:</strong> ${Alfred.escapeHtml(item.symptom)}</div>
                    ${item.observation ? `<div class="muted small mt-2"><strong>When:</strong> ${Alfred.escapeHtml(item.observation)}</div>` : ""}
                    ${item.probable_cause ? `<div class="muted small mt-2"><strong>Likely cause:</strong> ${Alfred.escapeHtml(item.probable_cause)}</div>` : ""}
                    ${item.suggested_action ? `<div class="muted small mt-2"><strong>What to do:</strong> ${Alfred.escapeHtml(item.suggested_action)}</div>` : ""}
                    ${item.service_center_note ? `<div class="muted small mt-2"><strong>What to say:</strong> ${Alfred.escapeHtml(item.service_center_note)}</div>` : ""}
                </div>
                <div class="text-end" style="min-width: 130px;">
                    <strong>${Alfred.formatCurrency(item.projected_cost || 0)}</strong>
                    <div class="muted small">rough cost</div>
                    <div class="mt-2"><button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteBikeIssue" data-id="${item.id}" aria-label="Delete issue ${Alfred.escapeHtml(item.symptom)}">Delete</button></div>
                </div>
            </div>
        </div>
    `).join("") : `<div class="empty-state">No problems reported.</div>`);
}

function installBikeProfileFormGuards() {
    const form = document.getElementById("bikeProfileForm");
    if (!form) {
        return;
    }
    const markDirty = event => {
        if (event.target?.closest?.("#bikeProfileForm")) {
            markBikeProfileEditorDirty();
        }
    };
    form.addEventListener("input", markDirty, true);
    form.addEventListener("change", markDirty, true);
    form.addEventListener("focusin", event => {
        if (event.target?.closest?.("#bikeCatalogMakeSelect, #bikeCatalogSelect")) {
            lockBikeCatalogInteraction();
        }
    }, true);
    form.addEventListener("pointerdown", event => {
        if (event.target?.closest?.("#bikeCatalogMakeSelect, #bikeCatalogSelect")) {
            lockBikeCatalogInteraction();
        }
    }, true);
    form.addEventListener("keydown", event => {
        if (event.target?.closest?.("#bikeCatalogMakeSelect, #bikeCatalogSelect")) {
            lockBikeCatalogInteraction();
        }
    }, true);
}

function lockBikeCatalogInteraction(durationMs = BIKE_CATALOG_INTERACTION_HOLD_MS) {
    const nextUntil = Date.now() + Number(durationMs || 0);
    bikeState.catalogInteractionUntil = Math.max(Number(bikeState.catalogInteractionUntil || 0), nextUntil);
    const root = document.getElementById("bikeServiceRoot");
    if (root && Alfred.lockLiveRefresh) {
        Alfred.lockLiveRefresh(root, durationMs);
    }
}

function isBikeCatalogInteractionActive() {
    const makeInput = document.getElementById("bikeCatalogMakeSelect");
    const modelSelect = document.getElementById("bikeCatalogSelect");
    const active = document.activeElement;
    return Boolean(
        Number(bikeState.catalogInteractionUntil || 0) > Date.now()
        || active === makeInput
        || active === modelSelect
    );
}

function markBikeProfileEditorDirty() {
    const form = document.getElementById("bikeProfileForm");
    if (form) {
        form.dataset.userEditing = "true";
    }
}

function clearBikeProfileEditorDirty() {
    const form = document.getElementById("bikeProfileForm");
    if (form) {
        form.dataset.userEditing = "false";
    }
    bikeState.catalogInteractionUntil = 0;
}

function isBikeProfileEditorDirty() {
    const form = document.getElementById("bikeProfileForm");
    if (!form) {
        return false;
    }
    return form.dataset.userEditing === "true" || form.contains(document.activeElement);
}

function hydrateBikeCatalogManufacturers(preferredMake = "", preferredCatalogKey = "", options = {}) {
    const makeInput = document.getElementById("bikeCatalogMakeSelect");
    if (!makeInput) {
        return Promise.resolve([]);
    }
    const vehicleType = document.getElementById("bikeProfileVehicleType")?.value || "";
    const manufacturers = catalogManufacturersForVehicleType(vehicleType);
    const nextMake = preferredMake || makeInput.value || "";
    renderCatalogMakeOptions(manufacturers, nextMake);
    if (makeInput.value !== nextMake) {
        makeInput.value = nextMake;
    }
    if (options.hydrateModels === false) {
        return Promise.resolve(bikeState.catalog);
    }
    return hydrateBikeCatalog({ preferredCatalogKey });
}

function renderCatalogMakeOptions(manufacturers, selectedMake = "") {
    const datalist = document.getElementById("bikeCatalogMakeOptions");
    if (!datalist) {
        return;
    }
    const entries = [...(manufacturers || [])];
    const normalizedSelected = normalizeCatalogMake(selectedMake);
    if (normalizedSelected && !entries.some(item => normalizeCatalogMake(item.make) === normalizedSelected)) {
        entries.push({ make: selectedMake, model_count: 0, vehicle_types: [] });
    }
    entries.sort((left, right) => left.make.localeCompare(right.make));
    Alfred.setHTMLIfChanged(datalist, entries.map(item => {
        const label = item.model_count ? `${item.make} (${Alfred.formatNumber(item.model_count, 0)})` : item.make;
        return `<option value="${Alfred.escapeHtml(item.make)}" label="${Alfred.escapeHtml(label)}"></option>`;
    }).join(""));
}

function scheduleBikeCatalogHydration() {
    clearTimeout(bikeCatalogMakeTimer);
    bikeCatalogMakeTimer = setTimeout(() => {
        hydrateBikeCatalog();
    }, 250);
}

function hydrateBikeCatalog(options = {}) {
    const modelSelect = document.getElementById("bikeCatalogSelect");
    if (!modelSelect) {
        return Promise.resolve([]);
    }
    const vehicleType = document.getElementById("bikeProfileVehicleType")?.value || "";
    const make = document.getElementById("bikeCatalogMakeSelect")?.value || "";
    const preferredCatalogKey = options.preferredCatalogKey || "";
    const requestToken = ++bikeCatalogFetchToken;

    if (!make) {
        bikeState.catalog = [];
        bikeState.catalogRequestKey = "";
        Alfred.syncSelectOptions(modelSelect, [], {
            includeBlank: true,
            blankLabel: "Choose a make first",
            fallbackValue: "",
            disableWhenEmpty: true,
        });
        return Promise.resolve([]);
    }

    const requestKey = `${vehicleType || "all"}|${make}`;
    const renderCatalog = models => {
        Alfred.syncSelectOptions(modelSelect, models, {
            includeBlank: true,
            blankLabel: "Choose a known model or leave blank for custom",
            currentValue: preferredCatalogKey || modelSelect.value,
            preferredValue: preferredCatalogKey,
            fallbackValue: "",
            getValue: item => item.catalog_key,
            getLabel: item => item.display_name,
            disableWhenEmpty: true,
        });
        return models;
    };

    if (bikeState.catalogRequestKey === requestKey) {
        return Promise.resolve(renderCatalog(bikeState.catalog));
    }

    if (!isBikeCatalogInteractionActive()) {
        Alfred.syncSelectOptions(modelSelect, [], {
            includeBlank: true,
            blankLabel: "Loading models...",
            fallbackValue: "",
            disableWhenEmpty: true,
        });
    }

    const params = new URLSearchParams();
    if (vehicleType) {
        params.set("vehicle_type", vehicleType);
    }
    params.set("make", make);

    return Alfred.fetchJSON(`/api/mobility/bike-models/catalog/?${params.toString()}`)
        .then(data => {
            const currentMake = document.getElementById("bikeCatalogMakeSelect")?.value || "";
            const currentVehicleType = document.getElementById("bikeProfileVehicleType")?.value || "";
            const currentRequestKey = `${currentVehicleType || "all"}|${currentMake}`;
            if (requestToken !== bikeCatalogFetchToken || currentRequestKey !== requestKey) {
                return bikeState.catalog;
            }
            bikeState.catalog = data.results || [];
            bikeState.catalogRequestKey = requestKey;
            if (isBikeCatalogInteractionActive() && document.activeElement === modelSelect) {
                return bikeState.catalog;
            }
            return renderCatalog(bikeState.catalog);
        })
        .catch(error => {
            if (requestToken !== bikeCatalogFetchToken) {
                return [];
            }
            bikeState.catalog = [];
            bikeState.catalogRequestKey = requestKey;
            Alfred.syncSelectOptions(modelSelect, [], {
                includeBlank: true,
                blankLabel: "Unable to load models for this make",
                fallbackValue: "",
                disableWhenEmpty: true,
            });
            showBikeServiceFeedback("bikeProfileFeedback", error.message || "Unable to load catalog models for the selected make.", "warning");
            return [];
        });
}

function catalogManufacturersForVehicleType(vehicleType) {
    const normalizedType = String(vehicleType || "").trim();
    return (bikeState.catalogManufacturers || []).filter(item => {
        const vehicleTypes = Array.isArray(item.vehicle_types) ? item.vehicle_types : [];
        return !normalizedType || !vehicleTypes.length || vehicleTypes.includes(normalizedType);
    });
}

function normalizeCatalogMake(value) {
    return String(value || "")
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, " ")
        .trim();
}

function buildCatalogManufacturersFromModels(models) {
    const grouped = new Map();
    (models || []).forEach(item => {
        const make = item.make || "";
        if (!make) {
            return;
        }
        if (!grouped.has(make)) {
            grouped.set(make, { make, model_count: 0, vehicle_types: new Set() });
        }
        const entry = grouped.get(make);
        entry.model_count += 1;
        if (item.vehicle_type) {
            entry.vehicle_types.add(item.vehicle_type);
        }
    });
    return Array.from(grouped.values())
        .map(item => ({ ...item, vehicle_types: Array.from(item.vehicle_types).sort() }))
        .sort((left, right) => left.make.localeCompare(right.make));
}

function hydrateBikeProfileSelectors() {
    ["bikeServiceProfile", "bikeServiceImportProfile", "bikeDocumentProfile", "bikeConditionProfile", "bikeIssueProfile", "bikeRefillProfile"].forEach(id => {
        const target = document.getElementById(id);
        if (!target) {
            return;
        }
        Alfred.syncSelectOptions(target, bikeState.profiles, {
            includeBlank: !bikeState.profiles.length,
            blankLabel: "Add a vehicle profile first",
            getValue: item => item.id,
            getLabel: item => `${item.display_name}${item.vehicle_type_label ? ` | ${item.vehicle_type_label}` : ""}${item.vehicle_number ? ` | ${item.vehicle_number}` : ""}`,
            disableWhenEmpty: true,
        });
    });
    syncSelectedProfileIntoForms();
}

function hydrateTravelPlanOptions(plans) {
    Alfred.syncSelectOptions("bikeIssueTravelPlan", plans, {
        includeBlank: true,
        blankLabel: "Optional trip link",
        getValue: item => item.id,
        getLabel: item => `${item.title} | ${item.destination}`,
    });
}

function syncCatalogIntoProfileForm(event) {
    lockBikeCatalogInteraction();
    markBikeProfileEditorDirty();
    const key = event.currentTarget.value;
    const match = bikeState.catalog.find(item => item.catalog_key === key);
    if (!match) {
        return;
    }
    document.getElementById("bikeProfileVehicleType").value = match.vehicle_type || "motorcycle";
    document.getElementById("bikeCatalogMakeSelect").value = match.make || "";
    document.getElementById("bikeProfileDisplayName").value = match.display_name || "";
    document.getElementById("bikeProfileModelName").value = match.model_name || "";
    document.getElementById("bikeProfileVariant").value = match.variant || "";
    document.getElementById("bikeProfileClass").value = match.bike_class || "roadster";
    document.getElementById("bikeProfileUsagePattern").value = match.vehicle_type === "car" ? "essential" : "personal";
    document.getElementById("bikeProfileEngineCc").value = valueOrEmpty(match.engine_cc);
    document.getElementById("bikeProfileFuelTank").value = valueOrEmpty(match.fuel_tank_capacity_l);
    document.getElementById("bikeProfileMileage").value = valueOrEmpty(match.expected_mileage_kmpl);
    document.getElementById("bikeProfileFuelType").value = match.fuel_type || "petrol";
    document.getElementById("bikeProfileServiceIntervalKm").value = valueOrEmpty(match.service_interval_km);
    document.getElementById("bikeProfileServiceIntervalDays").value = valueOrEmpty(match.service_interval_days);
    document.getElementById("bikeProfileCruisingSpeed").value = valueOrEmpty(match.optimal_cruising_speed_kmph);
}

function valueOrEmpty(value) {
    return value == null ? "" : value;
}

function populateBikeProfileForm(profile) {
    document.getElementById("bikeProfileId").value = profile.id || "";
    document.getElementById("bikeProfileVehicleType").value = profile.vehicle_type || "motorcycle";
    hydrateBikeCatalogManufacturers(profile.make || "", profile.catalog_key || "");
    document.getElementById("bikeProfileDisplayName").value = profile.display_name || "";
    document.getElementById("bikeProfileModelName").value = profile.model_name || "";
    document.getElementById("bikeProfileVariant").value = profile.variant || "";
    document.getElementById("bikeProfileVehicleNumber").value = profile.vehicle_number || "";
    document.getElementById("bikeProfileClass").value = profile.bike_class || "roadster";
    document.getElementById("bikeProfileUsagePattern").value = profile.usage_pattern || "personal";
    document.getElementById("bikeProfileMarketValue").value = valueOrEmpty(profile.estimated_market_value);
    document.getElementById("bikeProfileIncomeSupport").value = valueOrEmpty(profile.monthly_income_support);
    document.getElementById("bikeProfileValueCurrency").value = profile.value_currency || "";
    document.getElementById("bikeProfileIncomeSupportCurrency").value = profile.income_support_currency || "";
    document.getElementById("bikeProfileEngineCc").value = valueOrEmpty(profile.engine_cc);
    document.getElementById("bikeProfileFuelTank").value = valueOrEmpty(profile.fuel_tank_capacity_l);
    document.getElementById("bikeProfileMileage").value = valueOrEmpty(profile.expected_mileage_kmpl);
    document.getElementById("bikeProfileFuelType").value = profile.fuel_type || "petrol";
    document.getElementById("bikeProfileServiceIntervalKm").value = valueOrEmpty(profile.service_interval_km);
    document.getElementById("bikeProfileServiceIntervalDays").value = valueOrEmpty(profile.service_interval_days);
    document.getElementById("bikeProfileCruisingSpeed").value = valueOrEmpty(profile.optimal_cruising_speed_kmph);
    document.getElementById("bikeProfilePrimary").value = profile.is_primary ? "true" : "false";
    clearBikeProfileEditorDirty();
}

function syncBikeProfileEditor() {
    if (!bikeState.editingProfileId) {
        return;
    }
    const profile = bikeState.profiles.find(item => item.id === bikeState.editingProfileId);
    if (!profile) {
        resetBikeProfileForm();
        return;
    }
    populateBikeProfileForm(profile);
    setBikeProfileFormMode(profile);
}

function setBikeProfileFormMode(profile) {
    const submitButton = document.getElementById("bikeProfileSubmit");
    const cancelButton = document.getElementById("bikeProfileCancel");
    if (profile) {
        submitButton.textContent = `Update ${profile.display_name || "Vehicle"}`;
        cancelButton.classList.remove("d-none");
        return;
    }
    submitButton.textContent = "Save vehicle";
    cancelButton.classList.add("d-none");
}

function resetBikeProfileForm() {
    const form = document.getElementById("bikeProfileForm");
    bikeState.editingProfileId = null;
    form.reset();
    clearBikeProfileEditorDirty();
    document.getElementById("bikeProfileId").value = "";
    document.getElementById("bikeProfileVehicleType").value = "motorcycle";
    hydrateBikeCatalogManufacturers();
    document.getElementById("bikeProfileClass").value = "roadster";
    document.getElementById("bikeProfileUsagePattern").value = "personal";
    document.getElementById("bikeProfileFuelType").value = "petrol";
    document.getElementById("bikeProfilePrimary").value = "true";
    setBikeProfileFormMode(null);
}

function editBikeProfile(id) {
    const profile = bikeState.profiles.find(item => item.id === id);
    if (!profile) {
        showBikeServiceAlert("That vehicle could not be found.", "warning");
        return;
    }
    bikeState.editingProfileId = id;
    populateBikeProfileForm(profile);
    setBikeProfileFormMode(profile);
    showBikeServiceFeedback("bikeProfileFeedback", `Editing ${profile.display_name}. Update the fields and save to apply changes.`, "info");
}

function syncSelectedProfileIntoForms() {
    const activeId = document.getElementById("bikeServiceProfile").value || document.getElementById("bikeConditionProfile").value || document.getElementById("bikeIssueProfile").value || document.getElementById("bikeRefillProfile").value;
    const profile = bikeState.profiles.find(item => String(item.id) === String(activeId)) || bikeState.profiles[0];
    if (!profile) {
        return;
    }
    document.getElementById("bikeServiceProfileId").value = profile.id;
    document.getElementById("bikeServiceBikeName").value = profile.display_name || "";
    document.getElementById("bikeServiceVehicleNumber").value = profile.vehicle_number || "";
    document.getElementById("bikeConditionProfileId").value = profile.id;
    document.getElementById("bikeConditionBikeName").value = profile.display_name || "";
    document.getElementById("bikeConditionVehicleNumber").value = profile.vehicle_number || "";
    document.getElementById("bikeRefillProfileId").value = profile.id;
    document.getElementById("bikeRefillBikeName").value = profile.display_name || "";
    document.getElementById("bikeRefillVehicleNumber").value = profile.vehicle_number || "";
    const issueProfile = document.getElementById("bikeIssueProfile");
    if (issueProfile && !issueProfile.value) {
        issueProfile.value = String(profile.id);
    }
}

function renderBikeCharts(charts, benchmarkIsEstimate = false) {
    const serviceLabels = charts.service_cost_trend?.labels || [];
    const serviceValues = charts.service_cost_trend?.values || [];
    const mixLabels = charts.cost_mix?.labels || [];
    const issueValues = charts.issue_breakdown?.values || [];
    const mileageLabels = charts.mileage_trend?.labels || [];
    const actualMileageValues = charts.mileage_trend?.actual_values || [];
    const optimalMileageValues = charts.mileage_trend?.optimal_values || [];

    bikeServiceCostChart = drawChart(bikeServiceCostChart, "bikeServiceCostChart", "bar", {
        labels: serviceLabels,
        datasets: [{ label: "Service cost", data: serviceValues }],
    });
    setChartMeta(
        "bikeServiceCostChartMeta",
        serviceLabels.length ? "" : "No services yet."
    );

    bikeServiceMixChart = drawChart(bikeServiceMixChart, "bikeServiceMixChart", "line", {
        labels: mixLabels,
        datasets: [
            { label: "Service", data: charts.cost_mix?.service_values || [], fill: true, tension: 0.25 },
            { label: "Trips", data: charts.cost_mix?.trip_values || [], fill: true, tension: 0.25 },
        ],
    });
    setChartMeta(
        "bikeServiceMixChartMeta",
        mixLabels.length ? "" : "No trips or services with a cost yet."
    );

    bikeServiceIssueChart = drawChart(bikeServiceIssueChart, "bikeServiceIssueChart", "doughnut", {
        labels: charts.issue_breakdown?.labels || [],
        datasets: [{ data: issueValues, backgroundColor: ["#148f63", "#d97904", "#c44a3d", "#7a0f1f"], alfredKeepColors: true }],
    });
    setChartMeta(
        "bikeServiceIssueChartMeta",
        issueValues.some(value => Number(value || 0) > 0) ? "" : "No open problems."
    );

    bikeMileageChart = drawChart(bikeMileageChart, "bikeMileageChart", "line", {
        labels: mileageLabels,
        datasets: [
            {
                label: "Your mileage",
                data: actualMileageValues,
                fill: true,
                tension: 0.25,
                pointRadius: 4,
                pointHoverRadius: 5,
            },
            {
                label: benchmarkIsEstimate ? "Typical for this kind" : "Expected",
                data: optimalMileageValues,
                borderDash: [6, 6],
                fill: false,
                tension: 0,
                pointRadius: 2,
            },
        ],
    }, {
        scales: { y: { beginAtZero: false } },
    });
    setChartMeta(
        "bikeMileageChartMeta",
        actualMileageValues.length
            ? `From ${counted(actualMileageValues.length, "refill")}.`
            : "No refills yet. Add one each time you fill up."
    );
}

function drawChart(existing, elementId, type, data, extraOptions = {}) {
    return Alfred.renderChart(existing, document.getElementById(elementId), {
        type,
        data,
        options: {
            plugins: { legend: { position: "bottom" } },
            scales: type === "doughnut" ? {} : { y: { beginAtZero: true } },
            ...extraOptions,
        },
    });
}

function setChartMeta(elementId, message) {
    const target = document.getElementById(elementId);
    if (target) {
        target.textContent = message;
    }
}

function submitBikeProfile(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const isEditing = Boolean(bikeState.editingProfileId);
    const payload = buildBikeProfilePayload(form);
    const url = isEditing ? `/api/mobility/bikes/${bikeState.editingProfileId}/` : "/api/mobility/bikes/";
    const method = isEditing ? "PATCH" : "POST";
    Alfred.fetchJSON(url, { method, body: JSON.stringify(payload) })
        .then(profile => {
            resetBikeProfileForm();
            // Say what the catalog check found: a custom vehicle was reported as "verified" (in-app check 2026-12-12).
            const found = profile?.verification_status === "custom" || !profile?.verification_status_label
                ? "no catalog match, so it stays unverified" : `catalog check: ${profile.verification_status_label}`;
            showBikeServiceFeedback("bikeProfileFeedback", `Vehicle profile ${isEditing ? "updated" : "saved"}; ${found}.`, "success");
            loadBikeServiceDashboard();
        })
        .catch(error => showBikeServiceFeedback("bikeProfileFeedback", error.message, "danger"));
}

function buildBikeProfilePayload(form) {
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.make = String(payload.make || "").trim();
    payload.is_primary = payload.is_primary === "true";
    payload.estimated_market_value = Number(payload.estimated_market_value || 0);
    payload.monthly_income_support = Number(payload.monthly_income_support || 0);
    payload.engine_cc = payload.engine_cc === "" ? null : Number(payload.engine_cc);
    payload.fuel_tank_capacity_l = payload.fuel_tank_capacity_l === "" ? null : Number(payload.fuel_tank_capacity_l);
    payload.expected_mileage_kmpl = payload.expected_mileage_kmpl === "" ? null : Number(payload.expected_mileage_kmpl);
    payload.service_interval_km = payload.service_interval_km === "" ? null : Number(payload.service_interval_km);
    payload.service_interval_days = payload.service_interval_days === "" ? null : Number(payload.service_interval_days);
    payload.optimal_cruising_speed_kmph = payload.optimal_cruising_speed_kmph === "" ? null : Number(payload.optimal_cruising_speed_kmph);
    return payload;
}

function submitBikeServiceImport(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fileInput = form.elements.service_file;
    const files = Array.from(fileInput?.files || []);
    if (!files.length) {
        showBikeServiceFeedback("bikeServiceImportFeedback", "Choose at least one bill first.", "warning");
        return;
    }

    const submitButton = form.querySelector("button[type='submit']");
    if (submitButton) {
        submitButton.disabled = true;
    }

    Alfred.showUploadProgress("bikeServiceImportFeedback", {
        phase: "preparing",
        percent: 0,
        current: 1,
        total: files.length,
    });

    Alfred.uploadFilesSequentially(
        files,
        (file, uploadContext) => Alfred.uploadJSON("/api/mobility/bike-services/import/", {
            method: "POST",
            body: Alfred.buildSingleFileFormData(form, "service_file", file),
            onUploadState: uploadContext?.reportProgress,
        }),
        {
            onProgress: state => Alfred.showUploadProgress("bikeServiceImportFeedback", state),
        },
    )
        .then(results => {
            const summary = summarizeBikeServiceImportBatch(results);
            if (summary.succeeded.length) {
                form.reset();
                loadBikeServiceDashboard();
            }
            showBikeServiceFeedback("bikeServiceImportFeedback", summary.message, summary.tone);
        })
        .finally(() => {
            if (submitButton) {
                submitButton.disabled = false;
            }
        });
}

function submitBikeServiceRecord(event) {
    event.preventDefault();
    syncSelectedProfileIntoForms();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.bike_profile = payload.bike_profile ? Number(payload.bike_profile) : Number(document.getElementById("bikeServiceProfile").value || 0) || null;
    payload.odometer_km = Number(payload.odometer_km || 0);
    payload.cost = Number(payload.cost || 0);
    payload.next_service_km = payload.next_service_km ? Number(payload.next_service_km) : null;
    payload.next_service_date = payload.next_service_date || null;

    Alfred.fetchJSON("/api/mobility/bike-services/", { method: "POST", body: JSON.stringify(payload) })
        .then(() => {
            form.reset();
            setBikeServiceDefaults();
            hydrateBikeProfileSelectors();
            showBikeServiceFeedback("bikeServiceRecordFeedback", "Service saved.", "success");
            loadBikeServiceDashboard();
        })
        .catch(error => showBikeServiceFeedback("bikeServiceRecordFeedback", error.message, "danger"));
}

function submitBikeRefill(event) {
    event.preventDefault();
    syncSelectedProfileIntoForms();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.bike_profile = payload.bike_profile ? Number(payload.bike_profile) : Number(document.getElementById("bikeRefillProfile").value || 0) || null;
    payload.odometer_km = payload.odometer_km ? Number(payload.odometer_km) : null;
    payload.trip_meter_km = Number(payload.trip_meter_km || 0);
    payload.fuel_liters = Number(payload.fuel_liters || 0);
    payload.total_cost = Number(payload.total_cost || 0);
    payload.is_full_tank = payload.is_full_tank === "true";

    Alfred.fetchJSON("/api/mobility/bike-refills/", { method: "POST", body: JSON.stringify(payload) })
        .then(() => {
            form.reset();
            setBikeServiceDefaults();
            hydrateBikeProfileSelectors();
            showBikeServiceFeedback("bikeRefillFeedback", "Refill saved.", "success");
            loadBikeServiceDashboard();
        })
        .catch(error => showBikeServiceFeedback("bikeRefillFeedback", error.message, "danger"));
}

function submitBikeIssue(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.bike_profile = payload.bike_profile ? Number(payload.bike_profile) : null;
    payload.travel_plan = payload.travel_plan ? Number(payload.travel_plan) : null;
    payload.odometer_km = payload.odometer_km ? Number(payload.odometer_km) : null;
    payload.actual_cost = payload.actual_cost ? Number(payload.actual_cost) : null;
    payload.next_action_at = payload.next_action_at || null;

    Alfred.fetchJSON("/api/mobility/bike-issues/", { method: "POST", body: JSON.stringify(payload) })
        .then(() => {
            form.reset();
            setBikeServiceDefaults();
            showBikeServiceFeedback("bikeIssueFeedback", "Problem saved. See what ALFRED suggests below.", "success");
            loadBikeServiceDashboard();
        })
        .catch(error => showBikeServiceFeedback("bikeIssueFeedback", error.message, "danger"));
}

function submitBikeDocumentUpload(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fileInput = form.elements.document_file;
    const files = Array.from(fileInput?.files || []);
    if (!files.length) {
        showBikeServiceFeedback("bikeDocumentFeedback", "Choose at least one file first.", "warning");
        return;
    }

    const submitButton = form.querySelector("button[type='submit']");
    if (submitButton) {
        submitButton.disabled = true;
    }

    Alfred.showUploadProgress("bikeDocumentFeedback", {
        phase: "preparing",
        percent: 0,
        current: 1,
        total: files.length,
    });

    Alfred.uploadFilesSequentially(
        files,
        (file, uploadContext) => Alfred.uploadJSON("/api/mobility/bike-documents/upload/", {
            method: "POST",
            body: Alfred.buildSingleFileFormData(form, "document_file", file),
            onUploadState: uploadContext?.reportProgress,
        }),
        {
            onProgress: state => Alfred.showUploadProgress("bikeDocumentFeedback", state),
        },
    )
        .then(results => {
            const summary = Alfred.summarizeUploadBatch(results, { itemLabel: "vehicle document", successVerb: "uploaded" });
            if (summary.succeeded.length) {
                form.reset();
                loadBikeServiceDashboard();
            }
            showBikeServiceFeedback("bikeDocumentFeedback", summary.message, summary.tone);
        })
        .finally(() => {
            if (submitButton) {
                submitButton.disabled = false;
            }
        });
}

function submitBikeCondition(event) {
    event.preventDefault();
    syncSelectedProfileIntoForms();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.bike_profile = payload.bike_profile ? Number(payload.bike_profile) : Number(document.getElementById("bikeConditionProfile").value || 0) || null;
    payload.odometer_km = payload.odometer_km ? Number(payload.odometer_km) : null;

    Alfred.fetchJSON("/api/mobility/bike-conditions/", { method: "POST", body: JSON.stringify(payload) })
        .then(() => {
            form.reset();
            setBikeServiceDefaults();
            hydrateBikeProfileSelectors();
            showBikeServiceFeedback("bikeConditionFeedback", "Condition check saved.", "success");
            loadBikeServiceDashboard();
        })
        .catch(error => showBikeServiceFeedback("bikeConditionFeedback", error.message, "danger"));
}

function deleteBikeProfile(id) {
    deleteBikeEntity(`/api/mobility/bikes/${id}/`, "Delete this vehicle? Its services and papers stay.");
}

function deleteBikeServiceRecord(id) {
    deleteBikeEntity(`/api/mobility/bike-services/${id}/`, "Delete this service?");
}

function deleteBikeRefill(id) {
    deleteBikeEntity(`/api/mobility/bike-refills/${id}/`, "Delete this refill?");
}

function deleteBikeIssue(id) {
    deleteBikeEntity(`/api/mobility/bike-issues/${id}/`, "Delete this problem?");
}

function deleteBikeDocument(id) {
    deleteBikeEntity(`/api/mobility/bike-documents/${id}/`, "Delete this paper?");
}

function deleteBikeCondition(id) {
    deleteBikeEntity(`/api/mobility/bike-conditions/${id}/`, "Delete this condition check?");
}

function deleteBikeEntity(url, promptText) {
    if (!window.confirm(promptText)) {
        return;
    }
    Alfred.fetchJSON(url, { method: "DELETE" })
        .then(loadBikeServiceDashboard)
        .catch(error => showBikeServiceAlert(error.message, "danger"));
}

function showBikeServiceFeedback(elementId, message, tone) {
    const target = document.getElementById(elementId);
    target.className = `alert alert-${tone} mb-0`;
    target.textContent = message;
    target.classList.remove("d-none");
}

function showBikeServiceAlert(message, tone) {
    const target = document.getElementById("bikeServicePageAlert");
    target.className = message ? `alert alert-${tone} mb-4` : "d-none mb-4";
    target.textContent = message;
}

function statusTone(priority) {
    return priority === "critical" || priority === "high" ? "status-high" : (priority === "medium" ? "status-guarded" : "status-low");
}

function documentStatusTone(status) {
    if (status === "expired" || status === "missing") {
        return "status-high";
    }
    if (status === "expiring_soon" || status === "incomplete") {
        return "status-guarded";
    }
    return "status-low";
}

function partStatusTone(status) {
    if (status === "urgent" || status === "service") {
        return "status-high";
    }
    if (status === "watch") {
        return "status-guarded";
    }
    return "status-low";
}

function routeWearTone(status) {
    if (status === "high" || status === "urgent") {
        return "status-high";
    }
    if (status === "watch" || status === "medium") {
        return "status-guarded";
    }
    return "status-low";
}

function humanizeToken(value) {
    return String(value || "")
        .replace(/[_-]+/g, " ")
        .replace(/\b\w/g, char => char.toUpperCase())
        .trim();
}

// [name, value, note]: one quiet line for each fact.
function renderFacts(rows) {
    return rows.map(([label, value, note]) => `
        <div class="data-row">
            <span class="muted">${Alfred.escapeHtml(label)}</span>
            <span class="text-end"><strong>${Alfred.escapeHtml(String(value))}</strong>${note ? `<br><span class="muted small">${Alfred.escapeHtml(note)}</span>` : ""}</span>
        </div>`).join("");
}

function formatMaybeDateTime(value) {
    return value && value.includes("T") ? Alfred.formatDateTime(value) : Alfred.formatDate(value);
}

function setBikeServiceDefaults() {
    document.getElementById("bikeServiceDate").value = todayLocal();
    const refillDate = document.getElementById("bikeRefillDate");
    refillDate.value = bikeState.serverDate || todayLocal();
    delete refillDate.dataset.edited;
    document.getElementById("bikeIssueReportedAt").value = currentDateTimeLocal();
    document.getElementById("bikeConditionCapturedAt").value = currentDateTimeLocal();
    document.getElementById("bikeRefillFullTank").value = "true";
}

function summarizeBikeServiceImportBatch(results) {
    const summary = Alfred.summarizeUploadBatch(results, { itemLabel: "service file", successVerb: "imported" });
    const createdLogs = summary.succeeded.filter(result => result.data?.service_record && !result.data?.duplicate).length;
    const replayed = summary.succeeded.filter(result => result.data?.duplicate).length;
    const held = summary.succeeded.filter(result => result.data?.cost_held_for_review).length;
    return {
        ...summary,
        tone: held && !summary.failed.length ? "warning" : summary.tone,
        message: `${summary.message}${createdLogs ? ` ${createdLogs} service log${createdLogs === 1 ? "" : "s"} created.` : ""}${replayed ? ` ${replayed} already imported; existing logs preserved.` : ""}${held ? ` ${held} cost${held === 1 ? "" : "s"} not counted yet: review in Documents.` : ""}`,
    };
}

Alfred.onAction({
    editBikeProfile: button => editBikeProfile(Number(button.dataset.id)),
    deleteBikeProfile: button => deleteBikeProfile(Number(button.dataset.id)),
    deleteBikeDocument: button => deleteBikeDocument(Number(button.dataset.id)),
    deleteBikeRefill: button => deleteBikeRefill(Number(button.dataset.id)),
    deleteBikeCondition: button => deleteBikeCondition(Number(button.dataset.id)),
    deleteBikeServiceRecord: button => deleteBikeServiceRecord(Number(button.dataset.id)),
    deleteBikeIssue: button => deleteBikeIssue(Number(button.dataset.id)),
});
