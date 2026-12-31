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
