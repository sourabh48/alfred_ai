let familyChart;

document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("familyRoot")) {
        return;
    }

    document.getElementById("dependentForm").addEventListener("submit", submitDependentForm);
    loadFamilyDashboard();
    Alfred.enableLiveRefresh("family-live", loadFamilyDashboard, { rootId: "familyRoot" });
});

function loadFamilyDashboard() {
    return Promise.all([
        Alfred.fetchJSON("/api/family/"),
        Alfred.fetchJSON("/api/family/growth/"),
    ])
        .then(([dependents, growth]) => {
            renderFamilyHero(growth);
            renderFamilySummary(dependents, growth);
            renderFamilyChart(growth.projections || []);
            renderFamilyInsights(growth.insights || []);
            renderFamilyTable(dependents);
            Alfred.clearPageAlert("familyRoot");
        })
        .catch(error => {
            Alfred.upsertPageAlert("familyRoot", error.message, "danger");
        });
}

function renderFamilyHero(growth) {
    document.getElementById("familyNetWorthValue").textContent = growth.current_net_worth == null ? "Not added yet" : Alfred.formatCurrency(growth.current_net_worth);
    const linkedAccounts = Number(growth.linked_family_account_count || 0);
    const sharedAccounts = Number(growth.linked_family_financial_account_count || 0);
    document.getElementById("familyNetWorthBasis").textContent = sharedAccounts
        ? `What you own minus what you owe, including ${Alfred.formatNumber(sharedAccounts, 0)} consenting linked account${sharedAccounts === 1 ? "" : "s"}`
        : "What you own minus what you owe";
    document.getElementById("familyHeroCopy").textContent = linkedAccounts
        ? `${Alfred.formatNumber(linkedAccounts, 0)} linked account${linkedAccounts === 1 ? "" : "s"} share with you`
        : (growth.projections || []).length ? `The ten-year figure assumes ${Alfred.formatNumber(growth.growth_rate || 0)}% growth a year` : "The ten-year figure appears once you own more than you owe";
}

function renderFamilySummary(dependents, growth) {
    const yearTen = (growth.projections || []).at(-1);
    const cards = [
        { title: "Depend on you", value: Alfred.formatNumber(growth.dependents_count || dependents.length, 0), copy: "People on the list below" },
        { title: "Sharing with you", value: Alfred.formatNumber(growth.linked_family_account_count || 0, 0), copy: "Family members who said yes" },
        { title: "In ten years", value: yearTen ? Alfred.formatCurrency(yearTen.projected_net_worth) : "Not known yet", copy: yearTen ? "If things go on as now" : "Needs you to own more than you owe" },
    ];

    Alfred.setHTML(document.getElementById("familySummaryCards"), cards.map(card => `
        <article class="metric-card">
            <p class="metric-kicker">${card.title}</p>
            <h2 class="metric-value">${card.value}</h2>
            <p class="metric-caption">${card.copy}</p>
        </article>
    `).join(""));
}

function renderFamilyChart(items) {
    const canvas = document.getElementById("familyNetChart");
    familyChart = Alfred.renderChart(familyChart, canvas, {
        type: "line",
        data: {
            labels: items.map(item => `Year ${item.year}`),
            datasets: [{
                label: "What the family could be worth",
                data: items.map(item => item.projected_net_worth),
                fill: true,
                tension: 0.25,
            }],
        },
        options: { plugins: { legend: { display: false } } },
    });
}

function renderFamilyInsights(items) {
    const target = document.getElementById("familyInsightList");
    if (!items.length) {
        Alfred.setHTML(target, `<li class="insight-item">Nothing to say yet.</li>`);
        return;
    }
    Alfred.setHTML(target, items.map(item => `<li class="insight-item">${Alfred.escapeHtml(item)}</li>`).join(""));
}

function renderFamilyTable(items) {
    const body = document.getElementById("familyTableBody");
    if (!items.length) {
        Alfred.setHTML(body, `<tr><td colspan="3" class="text-center muted py-4">Nobody here yet. Add someone with the form above.</td></tr>`);
        return;
    }

    Alfred.setHTML(body, items.map(item => `
        <tr>
            <td class="fw-semibold">${Alfred.escapeHtml(item.name)}</td>
            <td>${Alfred.escapeHtml(item.relation)}</td>
            <td class="text-end">${Alfred.formatNumber(item.age, 0)}</td>
        </tr>
    `).join(""));
}

function submitDependentForm(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.age = Number(payload.age || 0);

    Alfred.fetchJSON("/api/family/", {
        method: "POST",
        body: JSON.stringify(payload),
    })
        .then(() => {
            form.reset();
            showFamilyFeedback("Dependent added.", "success");
            loadFamilyDashboard();
        })
        .catch(error => showFamilyFeedback(error.message, "danger"));
}

function showFamilyFeedback(message, tone) {
    const box = document.getElementById("dependentFormFeedback");
    box.className = `alert alert-${tone} mb-0`;
    box.textContent = message;
    box.classList.remove("d-none");
}
