document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("reportsRoot")) {
        return;
    }

    loadReportsDashboard();
    Alfred.enableLiveRefresh("reports-live", loadReportsDashboard, { rootId: "reportsRoot" });
});

function loadReportsDashboard() {
    const requests = [
        Alfred.fetchJSON("/api/reports/"),
        Alfred.fetchJSON("/api/reports/tickets/"),
    ];

    return Promise.all(requests)
        .then(results => {
            const [reports, tickets] = results;
            renderReportsSummary(reports, tickets || []);
            renderReportsTable(reports);
            renderTicketActivity(tickets || []);
            renderTicketQueue(tickets || []);
            Alfred.clearPageAlert("reportsRoot");
        })
        .catch(error => {
            Alfred.upsertPageAlert("reportsRoot", error.message, "danger");
        });
}

function openProblems(tickets) {
    return tickets.filter(ticket => ticket.handled_by === "developer" && ticket.status !== "resolved");
}

function renderReportsSummary(reports, tickets) {
    const cards = [
        ["Need a fix", openProblems(tickets).length, "Problems still open"],
        ["Solved by ALFRED", tickets.filter(ticket => ticket.handled_by === "alfred").length, "Nothing for you to do"],
        ["Report files", reports.length, reports.length ? `Newest ${Alfred.formatDateTime(reports[0].created_at)}` : "None saved yet"],
    ];
    Alfred.setHTML(document.getElementById("reportSummaryCards"), cards.map(([title, count, copy]) => `
        <article class="surface-card">
            <p class="metric-kicker">${title}</p>
            <p class="metric-value">${Alfred.formatNumber(count, 0)}</p>
            <p class="metric-caption mb-0">${copy}</p>
        </article>
    `).join(""));
}

function renderReportsTable(reports) {
    const body = document.getElementById("reportsTableBody");
    if (!reports.length) {
        Alfred.setHTML(body, `<tr><td colspan="2" class="text-center muted py-4">No report files yet.</td></tr>`);
        return;
    }

    Alfred.setHTML(body, reports.map(report => `
        <tr>
            <td>${Alfred.formatDateTime(report.created_at)}</td>
            <td class="fw-semibold">${Alfred.escapeHtml(report.file_path)}</td>
        </tr>
    `).join(""));
}

function renderTicketActivity(tickets) {
    const target = document.getElementById("reportTicketActivity");
    const automated = tickets.filter(ticket => ticket.handled_by === "alfred").slice(0, 8);
    if (!automated.length) {
        Alfred.setHTML(target, `<div class="empty-state">Nothing yet. Small problems ALFRED solves by itself show here.</div>`);
        return;
    }

    Alfred.setHTML(target, automated.map(ticket => `
        <div class="mini-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(ticket.title)}</div>
                    <div class="muted small">${Alfred.escapeHtml(ticket.module_label || ticket.module)} · ${Alfred.escapeHtml(ticket.severity_label || ticket.severity)} · ${Alfred.formatDateTime(ticket.created_at)}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(ticket.summary || "")}</div>
                    <div class="small"><strong>What happened:</strong> ${Alfred.escapeHtml(ticket.resolution_summary || "Not looked at yet.")}</div>
                </div>
                <span class="status-pill ${ticket.handled_by === "alfred" ? "status-stable" : "status-high"}">${Alfred.escapeHtml(ticket.status_label || ticket.status)}</span>
            </div>
        </div>
    `).join(""));
}

function renderTicketQueue(tickets) {
    const target = document.getElementById("reportTicketQueue");
    const developerQueue = openProblems(tickets);
    if (!developerQueue.length) {
        Alfred.setHTML(target, `<div class="empty-state">No open problems.</div>`);
        return;
    }

    Alfred.setHTML(target, developerQueue.map(ticket => `
        <div class="mini-card">
            <div class="d-flex justify-content-between align-items-start gap-3">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(ticket.title)}</div>
                    <div class="muted small">${Alfred.escapeHtml(ticket.module_label || ticket.module)} · ${Alfred.escapeHtml(ticket.severity_label || ticket.severity)} · ${Alfred.escapeHtml(ticket.username || "Unknown user")} · ${Alfred.formatDateTime(ticket.created_at)}</div>
                    <div class="muted small mt-2">${Alfred.escapeHtml(ticket.summary || "")}</div>
                    <div class="small"><strong>What happened:</strong> ${Alfred.escapeHtml(ticket.resolution_summary || "Not looked at yet.")}</div>
                </div>
                <span class="status-pill ${ticket.status === "resolved" ? "status-stable" : (ticket.status === "triaged" ? "status-guarded" : "status-high")}">${Alfred.escapeHtml(ticket.status_label || ticket.status)}</span>
            </div>
        </div>
    `).join(""));
}
