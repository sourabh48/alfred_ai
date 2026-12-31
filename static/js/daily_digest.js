// ASSIST2-015: weather and news on Home, read only when the section is opened; each part shows its source and time.
document.addEventListener("DOMContentLoaded", () => {
    const section = document.querySelector("#homeDigest details");
    if (!section) return;
    const status = document.getElementById("homeDigestStatus"), weather = document.getElementById("homeDigestWeather"),
        news = document.getElementById("homeDigestNews");
    const when = value => value ? new Date(value).toLocaleString([], {dateStyle: "medium", timeStyle: "short"}) : "";
    const link = (href, text) => { const a = document.createElement("a"); a.href = href; a.textContent = text; return a; };
    section.addEventListener("toggle", async () => {
        if (!section.open || section.dataset.loaded) return;
        section.dataset.loaded = "1";
        status.textContent = "Reading weather and news…";
        let data;
        try { data = await Alfred.fetchJSON("/api/ai/digest/"); } catch (error) { delete section.dataset.loaded; status.textContent = error.message; return; }
        if (!data.weather.ok || !data.news.ok) delete section.dataset.loaded;  // opening it again asks again
        const w = data.weather;
        weather.replaceChildren(w.text);
        if (w.ok) weather.append(` ${w.note} ${w.source}${w.stale ? ", earlier reading" : ""}, ${when(w.as_of)}.`);
        else if (w.url) weather.append(" ", link(w.url, "Fix this"));
        // L3-AIR: warnings for the person's city, advice for those most at risk, and where air quality is shown.
        const found = data.warnings, list = rows => `<ul class="home-attention-list mb-2">${rows.join("")}</ul>`, line = (title, text) => `<li><span><strong>${Alfred.escapeHtml(title)}</strong><br><small>${Alfred.escapeHtml(text)}</small></span></li>`;
        Alfred.setHTMLIfChanged("homeDigestWarnings", `<h3 class="h6 mt-3 mb-1">Warnings for your city</h3>`
            + (found.rows.length ? list(found.rows.map(row => line(row.title, row.detail))) : `<p class="small mb-1">${w.ok ? "No heat, heavy rain or storm in today's forecast." : Alfred.escapeHtml(w.text)}</p>`)
            + (found.advice.length ? `<h4 class="h6 mt-2 mb-1">Who should take care</h4>${list(found.advice.map(row => line(`${row.who}, ${row.risk.toLowerCase()}`, row.text)))}<p class="small mb-1">${Alfred.escapeHtml(found.note)}</p>` : "")
            + `<p class="small mb-1">${found.checked ? `Official alerts from NDMA, checked ${Alfred.escapeHtml(when(found.checked))}.` : w.ok ? Alfred.escapeHtml(found.text) : "Official alerts were not checked."} <a href="${Alfred.escapeHtml(found.portal)}" target="_blank" rel="noopener noreferrer">Open NDMA's alerts</a></p>`
            + `<p class="small">${Alfred.escapeHtml(found.air.text)} <a href="${Alfred.escapeHtml(found.air.url)}" target="_blank" rel="noopener noreferrer">${Alfred.escapeHtml(found.air.label)}</a></p>`);
        const n = data.news;
        news.replaceChildren(...n.items.map(item => {
            const row = document.createElement("li"), story = link(item.url, item.title);
            story.target = "_blank"; story.rel = "noopener noreferrer";
            row.append(story, item.source ? ` — ${item.source}` : "");
            return row;
        }));
        status.textContent = n.ok ? `News: ${n.source}, ${when(n.as_of)}. Headlines only; ALFRED has not checked them.` : n.text;
    });
});
