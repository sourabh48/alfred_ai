function getCookie(name) {
    const cookieValue = document.cookie
        .split(";")
        .map(item => item.trim())
        .find(item => item.startsWith(`${name}=`));
    return cookieValue ? decodeURIComponent(cookieValue.split("=")[1]) : "";
}

let uiConfigCache = null;
const NAV_SCROLL_STORAGE_KEY = "alfred.nav.scrollTop";
const NAV_ACTIVE_LINK_STORAGE_KEY = "alfred.nav.lastHref";

function getUiConfigRoot() {
    if (uiConfigCache !== null) {
        return uiConfigCache;
    }
    const node = document.getElementById("alfred-ui-config");
    if (!node) {
        uiConfigCache = {};
        return uiConfigCache;
    }
    try {
        uiConfigCache = JSON.parse(node.textContent || "{}");
    } catch (_error) {
        uiConfigCache = {};
    }
    return uiConfigCache;
}

function getUiConfig(path, fallback = "") {
    const segments = String(path || "")
        .split(".")
        .map(item => item.trim())
        .filter(Boolean);
    let current = getUiConfigRoot();
    for (const segment of segments) {
        if (!current || typeof current !== "object" || !(segment in current)) {
            return fallback;
        }
        current = current[segment];
    }
    return current ?? fallback;
}

// The second half of a double click never saves again, and never answers "Really remove?" by itself.
document.addEventListener("click", event => {
    const button = event.detail > 1 && event.target.closest?.("button");
    if (button && ((button.type === "submit" && button.form) || button.dataset.sure)) { event.preventDefault(); event.stopImmediatePropagation(); }
}, true);

let activeRequestCount = 0;
let requestProgressTimer = null;
let requestProgressValue = 0;

function getSessionValue(key) {
    try {
        return window.sessionStorage.getItem(key) || "";
    } catch (_error) {
        return "";
    }
}

function setSessionValue(key, value) {
    try {
        window.sessionStorage.setItem(key, String(value ?? ""));
    } catch (_error) {
        // Ignore storage failures in locked-down browsers.
    }
}

function syncShellOffsets() {
    const navbar = document.querySelector(".alfred-navbar");
    const height = navbar ? navbar.offsetHeight : 78;
    document.documentElement.style.setProperty("--alfred-nav-height", `${Math.max(height, 64)}px`);
}

function getGlobalProgressElements() {
    const root = document.getElementById("alfredTopProgress");
    if (!root) {
        return {};
    }
    return {
        root,
        bar: root.querySelector(".alfred-top-progress-bar"),
    };
}

function paintGlobalProgress(value) {
    const { bar } = getGlobalProgressElements();
    if (!bar) {
        return;
    }
    bar.style.transform = `scaleX(${Math.max(0, Math.min(Number(value || 0), 100)) / 100})`;
}

function startGlobalProgressTicker() {
    if (requestProgressTimer) {
        return;
    }
    requestProgressTimer = window.setInterval(() => {
        if (activeRequestCount <= 0) {
            return;
        }
        requestProgressValue = Math.min(88, requestProgressValue + Math.max(1.5, (88 - requestProgressValue) * 0.16));
        paintGlobalProgress(requestProgressValue);
    }, 120);
}

function stopGlobalProgressTicker() {
    if (!requestProgressTimer) {
        return;
    }
    window.clearInterval(requestProgressTimer);
    requestProgressTimer = null;
}

function beginGlobalProgress() {
    const { root } = getGlobalProgressElements();
    activeRequestCount += 1;
    if (!root || activeRequestCount !== 1) {
        return;
    }
    requestProgressValue = 12;
    root.classList.remove("is-complete");
    root.classList.add("is-visible");
    paintGlobalProgress(requestProgressValue);
    startGlobalProgressTicker();
}

function endGlobalProgress() {
    const { root } = getGlobalProgressElements();
    activeRequestCount = Math.max(0, activeRequestCount - 1);
    if (!root || activeRequestCount > 0) {
        return;
    }
    stopGlobalProgressTicker();
    requestProgressValue = 100;
    paintGlobalProgress(requestProgressValue);
    root.classList.add("is-complete");
    window.setTimeout(() => {
        if (activeRequestCount > 0) {
            return;
        }
        root.classList.remove("is-visible", "is-complete");
        requestProgressValue = 0;
        paintGlobalProgress(0);
    }, 280);
}

function ensurePageBusyIndicator(root, label, options = {}) {
    if (options.mode !== "upload") {
        return null;
    }
    if (!root) {
        return null;
    }
    let indicator = root.querySelector("[data-alfred-page-progress]");
    if (!indicator) {
        indicator = document.createElement("div");
        indicator.className = "alfred-page-progress";
        indicator.dataset.alfredPageProgress = "true";
        indicator.innerHTML = `
            <div class="alfred-page-progress-copy"></div>
            <div class="alfred-page-progress-track">
                <div class="alfred-page-progress-bar"></div>
            </div>
        `;
        root.prepend(indicator);
    }
    const copy = indicator.querySelector(".alfred-page-progress-copy");
    if (copy) {
        copy.textContent = label || "Loading data";
    }
    return indicator;
}

function setPageBusy(rootId, busy, options = {}) {
    const root = resolveElement(rootId);
    if (!root || (busy && quietLiveLoads > 0)) {
        return;
    }
    root.dataset.pageBusy = busy ? "true" : "false";
    const indicator = ensurePageBusyIndicator(root, options.label || "", options);
    if (!indicator) {
        return;
    }

    if (busy) {
        indicator.classList.remove("is-complete");
        indicator.classList.add("is-visible");
        return;
    }

    indicator.classList.add("is-complete");
    window.setTimeout(() => {
        if (root.dataset.pageBusy === "true") {
            return;
        }
        indicator.classList.remove("is-visible", "is-complete");
    }, 260);
}

function installInteractiveSurfaceMotion() {
    if (window.__alfredSurfaceMotionInstalled) {
        return;
    }
    window.__alfredSurfaceMotionInstalled = true;
    const selector = ".surface-card, .metric-card, .auth-panel, .auth-hero, .status-card, .alfred-hero, .card";

    document.addEventListener("pointermove", event => {
        const surface = event.target instanceof Element ? event.target.closest(selector) : null;
        if (!surface) {
            return;
        }
        const bounds = surface.getBoundingClientRect();
        const x = ((event.clientX - bounds.left) / Math.max(bounds.width, 1)) * 100;
        const y = ((event.clientY - bounds.top) / Math.max(bounds.height, 1)) * 100;
        surface.style.setProperty("--pointer-x", `${Math.max(0, Math.min(x, 100)).toFixed(2)}%`);
        surface.style.setProperty("--pointer-y", `${Math.max(0, Math.min(y, 100)).toFixed(2)}%`);
        surface.classList.add("is-surface-active");
    });

    document.addEventListener("pointerout", event => {
        const surface = event.target instanceof Element ? event.target.closest(selector) : null;
        if (!surface) {
            return;
        }
        const related = event.relatedTarget instanceof Element ? event.relatedTarget.closest(selector) : null;
        if (related === surface) {
            return;
        }
        surface.classList.remove("is-surface-active");
    });
}

function installNavAnchorPersistence() {
    if (window.__alfredNavAnchorInstalled) {
        return;
    }
    window.__alfredNavAnchorInstalled = true;

    const sidebar = document.querySelector(".alfred-sidebar");
    if (!sidebar) {
        return;
    }

    const restoreSidebarPosition = () => {
        const savedTop = Number(getSessionValue(NAV_SCROLL_STORAGE_KEY) || 0);
        if (Number.isFinite(savedTop) && savedTop > 0) {
            sidebar.scrollTop = savedTop;
        }

        const savedHref = getSessionValue(NAV_ACTIVE_LINK_STORAGE_KEY);
        const links = Array.from(sidebar.querySelectorAll("a.nav-link"));
        const targetLink = links.find(link => (link.getAttribute("href") || "") === savedHref)
            || sidebar.querySelector("a.nav-link.active");
        if (targetLink instanceof HTMLElement) {
            window.requestAnimationFrame(() => {
                targetLink.scrollIntoView({ block: "nearest", inline: "nearest" });
            });
        }
    };

    restoreSidebarPosition();
    sidebar.addEventListener("scroll", () => {
        setSessionValue(NAV_SCROLL_STORAGE_KEY, Math.round(sidebar.scrollTop));
    }, { passive: true });

    sidebar.querySelectorAll("a.nav-link").forEach(link => {
        if (link.dataset.navAnchorBound === "true") {
            return;
        }
        link.dataset.navAnchorBound = "true";
        link.addEventListener("click", () => {
            setSessionValue(NAV_SCROLL_STORAGE_KEY, Math.round(sidebar.scrollTop));
            setSessionValue(NAV_ACTIVE_LINK_STORAGE_KEY, link.getAttribute("href") || "");
        });
    });
}

// Loaders catch their own errors, so a failed live reload is detected by this count.
let liveFetchFailures = 0;
// While a background reload runs, its requests show no progress bar or busy overlay: values just update in place.
let quietLiveLoads = 0;

// A form rejected by the server ({"payment_mode": ["This field may not be blank."]}) says which field and why.
function fieldErrors(payload) {
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) return "";
    return Object.entries(payload).filter(([, value]) => Array.isArray(value) && value.length && typeof value[0] === "string")
        .map(([name, value]) => `${name === "non_field_errors" ? "" : name.replace(/_/g, " ").replace(/^./, c => c.toUpperCase()) + ": "}${value[0]}`)
        .join(" ");
}

// A PDF locked with a password: ask for it and send the same form again. The server refused it before saving anything.
// The password stays in this page's memory only, so the next statement of the same batch opens without asking.
let pdfPassword = "";

function askPdfPassword(names, wrong) {
    const dialog = document.createElement("dialog");
    dialog.className = "alarm-ring";
    dialog.setAttribute("aria-labelledby", "pdfPasswordTitle");
    dialog.innerHTML = `<form method="dialog"><h2 id="pdfPasswordTitle">This PDF is locked</h2><p data-name></p>
        <label class="form-label" for="pdfPassword">Its password</label>
        <input id="pdfPassword" class="form-control mb-2" type="password" maxlength="200" autocomplete="off" required autofocus>
        <p class="small" role="alert" data-wrong></p>
        <p class="small">ALFRED opens it on this PC and forgets the password. The copy it keeps is unlocked.</p>
        <div class="alarm-ring-actions"><button class="btn btn-primary" value="open" data-no-icon>Open the PDF</button>
        <button class="btn btn-outline-secondary" value="cancel" formnovalidate data-no-icon>Cancel</button></div></form>`;
    dialog.querySelector("[data-name]").textContent = names;
    dialog.querySelector("[data-wrong]").textContent = wrong ? "That password did not open it. Check it and try again." : "";
    document.body.append(dialog);
    dialog.showModal();
    return new Promise(resolve => dialog.addEventListener("close", () => {
        const typed = dialog.returnValue === "open" ? dialog.querySelector("input").value : "";
        dialog.remove();
        resolve(typed);
    }));
}

async function withPdfPassword(body, send) {
    try { return await send(); } catch (locked) {
        if (locked.code !== "pdf_locked" || !(body instanceof FormData)) throw locked;
        const names = [...body.values()].filter(value => value instanceof File).map(file => file.name).join(", ");
        for (let typed = pdfPassword, wrong = false; ; wrong = Boolean(typed), typed = "") {
            const password = typed || await askPdfPassword(names, wrong);
            if (!password) throw locked;
            body.set("pdf_password", password);
            try {
                const result = await send();
                pdfPassword = password;
                return result;
            } catch (error) {
                if (error.code !== "pdf_password_wrong") throw error;
                typed = password === pdfPassword ? "" : password;
                pdfPassword = "";
            } finally { body.delete("pdf_password"); }
        }
    }
}

function fetchJSON(url, options = {}) {
    return withPdfPassword(options.body, () => requestJSON(url, options));
}

function requestJSON(url, options) {
    const {onResponse, ...requestOptions} = options;
    const config = {
        credentials: "same-origin",
        headers: { ...(options.headers || {}) },
        ...requestOptions,
    };

    if (!(config.body instanceof FormData) && !config.headers["Content-Type"] && config.body) {
        config.headers["Content-Type"] = "application/json";
    }

    if (!["GET", "HEAD", "OPTIONS", undefined].includes(config.method)) {
        config.headers["X-CSRFToken"] = getCookie("csrftoken");
    }

    const quiet = quietLiveLoads > 0;
    if (!quiet) beginGlobalProgress();
    return fetch(url, config)
        .catch(error => {
            liveFetchFailures += 1;
            throw error;
        })
        .then(async response => {
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                liveFetchFailures += 1;
                const error = new Error(payload.detail || payload.error || payload.message || fieldErrors(payload) || (response.status === 413 ? "This file exceeds the upload limit." : "Request failed. Please retry."));
                error.status = response.status;
                error.code = payload.code;
                error.payload = payload;
                error.reference = payload.error_id;
                throw error;
            }
            if (typeof onResponse === "function") onResponse(response);
            return payload;
        })
        .finally(() => {
            if (!quiet) endGlobalProgress();
        });
}

const CURRENCY_SYMBOLS = { INR: "₹", USD: "$", EUR: "€", GBP: "£" };

// UI2-004: the one money format, identical to alfred_ai.services.currency.money_text: -₹12,34,567.89, $1,000.00.
function formatCurrency(value, currency = "INR") {
    const amount = Number(value || 0);
    const digits = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Math.abs(amount));
    const code = currency || "INR";
    return `${amount < 0 && digits !== "0.00" ? "-" : ""}${CURRENCY_SYMBOLS[code] ?? `${code} `}${digits}`;
}

// UI2-004: how a headline figure is worked out, closed until asked for. Each line is already-escaped HTML.
function calcDetails(lines) {
    return lines && lines.length ? `<details class="metric-calc"><summary>How this is worked out</summary><ul>${lines.map(line => `<li>${line}</li>`).join("")}</ul></details>` : "";
}

// Display only: a converted figure from the server, in the viewer's locale. Records keep their own currency.
function formatApproximate(block, field, sign = "") {
    if (!block || block[field] == null || !block.currency) return "";
    return `≈ ${sign}${new Intl.NumberFormat(undefined, { style: "currency", currency: block.currency, maximumFractionDigits: 2 }).format(Number(block[field]))}`;
}

function approximateNote(display) {
    if (!display || !display.rate_date) return "No exchange rate is stored yet, so nothing is converted.";
    return `Approximate, using the ECB reference rate of ${display.rate_date}${display.stale ? " (over a week old)" : ""}. Your records keep their own currency.`;
}

// FIN-15 (owner 2026-11-20): amounts in another currency can lead with the recorded figure or the home-currency one.
// A per-viewer display choice only; records and totals never change.
function showHomeCurrency() {
    try { return localStorage.getItem("alfred.currencyView") === "home"; } catch { return false; }
}

function mountCurrencyToggle() {
    document.querySelectorAll("[data-currency-toggle]").forEach(holder => {
        const home = showHomeCurrency();
        const button = (view, label, active) => `<button type="button" class="btn ${active ? "btn-dark active" : "btn-light border"}" aria-pressed="${active}" data-currency-view="${view}">${label}</button>`;
        setHTML(holder, `<div class="btn-group btn-group-sm" role="group" aria-label="Show other currencies in">${button("original", "Original currency", !home)}${button("home", "Home currency", home)}</div>`);
        holder.addEventListener("click", event => {
            const view = event.target.closest("[data-currency-view]")?.dataset.currencyView;
            if (!view || (view === "home") === showHomeCurrency()) return;
            try { localStorage.setItem("alfred.currencyView", view); } catch { return; }
            window.location.reload();
        });
    });
}
document.addEventListener("DOMContentLoaded", mountCurrencyToggle);
// A wide table that scrolls sideways on a phone must take keyboard focus so arrow keys can scroll it.
function focusScrollBoxes(root) {
    root.querySelectorAll(".table-responsive:not([tabindex]), .stack-scroll:not([tabindex])").forEach(box => { box.tabIndex = 0; });
}
document.addEventListener("DOMContentLoaded", () => focusScrollBoxes(document));

function formatRecordedMoney(value) {
    if (!value || value.evidence_status === "unavailable") return "Financial evidence unavailable";
    const parts = typeof value.amount === "string" && value.amount.match(/^(-?)(0|[1-9]\d{0,30})\.(\d{2})$/);
    if (!parts) return "Amount unavailable";
    const symbols = {INR:"₹",USD:"$",EUR:"€",GBP:"£"};
    const known = typeof value.currency === "string" && Object.hasOwn(symbols,value.currency);
    const integer = new Intl.NumberFormat(value.currency === "INR" ? "en-IN" : "en-US").format(BigInt(parts[2]));
    return known ? `${parts[1]}${symbols[value.currency]}${integer}.${parts[3]} ${value.currency}` : `${parts[1]}${integer}.${parts[3]} · Currency not recorded`;
}

function formatPercent(value) {
    return `${Number(value || 0).toFixed(1)}%`;
}

function formatDate(value) {
    return new Date(`${value}T00:00:00`).toLocaleDateString("en-IN", {
        day: "2-digit",
        month: "short",
        year: "numeric",
    });
}

function todayLocal() {
    const now = new Date();
    const offsetMs = now.getTimezoneOffset() * 60000;
    return new Date(now.getTime() - offsetMs).toISOString().slice(0, 10);
}

function currentDateTimeLocal() {
    const now = new Date();
    const offsetMs = now.getTimezoneOffset() * 60000;
    return new Date(now.getTime() - offsetMs).toISOString().slice(0, 16);
}

function maskAccount(value) {
    const digits = String(value || "").replace(/\D/g, "");
    if (digits.length < 4) {
        return value || "";
    }
    return `****${digits.slice(-4)}`;
}

function formatDateTime(value) {
    return new Date(value).toLocaleString("en-IN", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
    });
}

function formatNumber(value, maximumFractionDigits = 1) {
    return new Intl.NumberFormat("en-IN", {
        maximumFractionDigits,
    }).format(Number(value || 0));
}

function escapeHtml(value) {
    return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll("\"", "&quot;")
        .replaceAll("'", "&#39;");
}

// For a double-quoted href only: anything but a plain web link stays inert.
function safeHref(value) {
    try {
        const url = new URL(value);
        if ((url.protocol === "https:" || url.protocol === "http:") && !url.username && !url.password) {
            return escapeHtml(url.href);
        }
    } catch (_) { /* Untrusted links stay inert. */ }
    return "#";
}

const clientIssueRegistry = new Map();

function clientBackgroundTasksDisabled() {
    return navigator.webdriver === true || document.body.dataset.disableClientBackgroundTasks === "true";
}

const liveRefreshRegistry = new Map();
const liveRefreshGuardRegistry = new WeakMap();

function isEditableElement(element) {
    if (!element) {
        return false;
    }
    return ["INPUT", "TEXTAREA", "SELECT"].includes(element.tagName) || Boolean(element.isContentEditable);
}

function lockLiveRefresh(root, durationMs = 3000) {
    if (!root) {
        return;
    }
    const currentUntil = Number(root.dataset.liveRefreshLockedUntil || 0);
    const nextUntil = Date.now() + Number(durationMs || 0);
    root.dataset.liveRefreshLockedUntil = String(Math.max(currentUntil, nextUntil));
}

function installLiveRefreshGuards(root, options = {}) {
    if (!root || liveRefreshGuardRegistry.has(root)) {
        return;
    }

    const holdMs = Number(options.interactionHoldMs || 3200);
    const shouldLockTarget = target => {
        if (!(target instanceof Element)) {
            return false;
        }
        return Boolean(
            target.closest(
                "form, details, summary, select, input, textarea, button, label, [role='button'], [data-live-refresh-hold], .dropdown, .dropdown-menu, .dropdown-toggle"
            )
        );
    };
    const lock = event => {
        if (!root.contains(event.target) || !shouldLockTarget(event.target)) {
            return;
        }
        lockLiveRefresh(root, holdMs);
    };
    const extendForTyping = event => {
        if (!root.contains(event.target) || !isEditableElement(event.target)) {
            return;
        }
        lockLiveRefresh(root, Math.max(holdMs, 4500));
    };

    root.addEventListener("pointerdown", lock, true);
    root.addEventListener("click", lock, true);
    root.addEventListener("focusin", lock, true);
    root.addEventListener("change", lock, true);
    root.addEventListener("keydown", extendForTyping, true);
    root.addEventListener("input", extendForTyping, true);
    root.addEventListener("toggle", lock, true);
    liveRefreshGuardRegistry.set(root, { holdMs });
}

function shouldPauseLiveRefresh(root) {
    if (document.hidden) {
        return true;
    }
    if (document.querySelector(".modal.show")) {
        return true;
    }
    if (root && Number(root.dataset.liveRefreshLockedUntil || 0) > Date.now()) {
        return true;
    }
    if (root && (root.dataset.liveRefreshBusy === "true" || root.querySelector("details[open], .dropdown-menu.show, [data-live-refresh-busy='true']"))) {
        return true;
    }
    const active = document.activeElement;
    if (!isEditableElement(active)) {
        return false;
    }
    if (!root) {
        return true;
    }
    return root.contains(active);
}

// Pages refetch only after the owner's data version changes (a save, import or family change), never on a timer.
// The old 1-second timer reloaded every page's full data each second and exceeded the per-account API limit.
const LIVE_VERSION_POLL_MS = 10000;
// The version this page was made with, so a change saved while it was still loading is not missed.
let liveVersion = JSON.parse(document.getElementById("alfred-live-version")?.textContent || "null") || null;
let liveVersionPending = false;
let liveVersionTimer = null;

function runLiveRefreshEntries() {
    liveRefreshRegistry.forEach(entry => entry.run());
}

function pollLiveVersion() {
    if (document.hidden || liveVersionPending || !liveRefreshRegistry.size) {
        return Promise.resolve();
    }
    liveVersionPending = true;
    // Plain fetch: a tiny check must not flash the page progress bar.
    return fetch("/api/session/data-version/", { credentials: "same-origin", cache: "no-store", redirect: "error", headers: { Accept: "application/json" } })
        .then(response => (response.ok ? response.json() : null))
        .then(payload => {
            const next = payload && typeof payload.version === "string" ? payload.version : null;
            if (!next) {
                return;
            }
            if (liveVersion !== null && next !== liveVersion) {
                liveRefreshRegistry.forEach(entry => { entry.stale = true; });
            }
            liveVersion = next;
        })
        .catch(() => {})
        .finally(() => {
            liveVersionPending = false;
            // A request failed since this section last loaded (its first load, a rate limit, a server error):
            // load it again rather than leave it broken until the data changes.
            liveRefreshRegistry.forEach(entry => {
                if (!entry.inFlight && entry.seenFailures !== liveFetchFailures) {
                    entry.stale = true;
                    entry.seenFailures = liveFetchFailures;
                }
            });
            runLiveRefreshEntries();
        });
}

function enableLiveRefresh(key, loadFn, options = {}) {
    // intervalMs is now the minimum gap between this section's reloads, protecting expensive endpoints.
    const minGapMs = Number(options.intervalMs || 0);
    const rootId = options.rootId || "";
    disableLiveRefresh(key);

    // A page fetched ahead of its click may be a few minutes old, so its first check always reads again.
    const early = performance.getEntriesByType("navigation")[0]?.deliveryType === "navigational-prefetch";
    const entry = { stale: early, inFlight: false, lastStarted: Date.now(), retryAt: 0, retryDelay: 0, seenFailures: liveFetchFailures };
    entry.run = () => {
        const root = rootId ? document.getElementById(rootId) : document.body;
        if (rootId && !root) {
            disableLiveRefresh(key);
            return;
        }
        installLiveRefreshGuards(root, options);
        // A paused or skipped (loader returned false) reload retries at the next check; a failed one backs off.
        if (!entry.stale || entry.inFlight || shouldPauseLiveRefresh(root) || Date.now() - entry.lastStarted < minGapMs
            || Date.now() < entry.retryAt) {
            return;
        }
        entry.stale = false;
        entry.inFlight = true;
        entry.lastStarted = Date.now();
        const failuresBefore = liveFetchFailures;
        quietLiveLoads += 1;
        const failed = () => {
            // 10 s doubling to 5 min, so a failing or rate-limited endpoint is not hammered.
            entry.stale = true;
            entry.retryDelay = Math.min(Math.max(entry.retryDelay * 2, LIVE_VERSION_POLL_MS), 300000);
            entry.retryAt = Date.now() + entry.retryDelay;
        };
        Promise.resolve(loadFn({ live: true }))
            .then(result => {
                if (liveFetchFailures !== failuresBefore) failed();
                else if (result === false) entry.stale = true;
                else entry.retryDelay = 0;
            })
            .catch(failed)
            .finally(() => {
                quietLiveLoads -= 1;
                entry.inFlight = false;
                // This load's own failures are already handled by the backoff above.
                entry.seenFailures = liveFetchFailures;
            });
    };
    liveRefreshRegistry.set(key, entry);
    if (!liveVersionTimer) {
        liveVersionTimer = window.setInterval(pollLiveVersion, LIVE_VERSION_POLL_MS);
        document.addEventListener("visibilitychange", pollLiveVersion);
    }
    if (liveVersion === null) {
        pollLiveVersion();
    }
}

function disableLiveRefresh(key) {
    liveRefreshRegistry.delete(key);
}

// Replace only the child nodes whose markup changed, so unchanged cards and values are not rebuilt.
// Use only where the caller does not attach listeners to the children afterwards (kept nodes would get them twice).
// icons.js adds decorative button icons; compare pages without them so a refresh with the same content changes nothing.
// Parts other scripts add after rendering (button icons, glossary.js term help) do not count as a change of content.
function withoutButtonIcons(node) {
    if (node.nodeType !== 1 || !(node.matches("[data-term-checked]") || node.querySelector(".alfred-btn-icon, [data-term-checked]"))) {
        return node;
    }
    const copy = node.cloneNode(true);
    copy.querySelectorAll(".alfred-btn-icon, .term-tip").forEach(part => part.remove());
    [copy, ...copy.querySelectorAll("[data-term-checked]")].forEach(item => item.removeAttribute("data-term-checked"));
    return copy;
}

function setHTML(target, html) {
    if (!target) {
        return;
    }
    const template = document.createElement("template");
    template.innerHTML = html;
    focusScrollBoxes(template.content);  // also the tables a script draws after the page has loaded
    const next = [...template.content.childNodes];
    const current = [...target.childNodes];
    // One to three rows added to a list that was already there ease in; a first fill or a reordering does not.
    const added = next.length - current.length, before = added > 0 && added < 4 && current.length > 1 ? new Set(current.map(node => withoutButtonIcons(node).outerHTML)) : null;
    if (before && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
        const fresh = next.filter(node => node.nodeType === 1 && !before.has(node.outerHTML));
        if (fresh.length <= added) fresh.forEach(node => requestAnimationFrame(() => node.animate([{opacity: 0, transform: "translateY(-6px)"}, {opacity: 1, transform: "none"}], {duration: 260, easing: "ease-out"})));
    }
    next.forEach((node, index) => {
        const old = current[index];
        if (!old) {
            target.appendChild(node);
        } else if (!withoutButtonIcons(old).isEqualNode(node)) {
            target.replaceChild(node, old);
        }
    });
    current.slice(next.length).forEach(node => node.remove());
}

// Update an existing chart in place instead of redrawing it. New figures glide from the old ones; a refresh that brings the
// same figures moves nothing. A chart makes its entrance once per page visit, also when a page rebuilds its canvas.
const chartsSeen = new Set();
function renderChart(existing, canvas, config) {
    if (existing && existing.canvas === canvas && existing.config.type === config.type) {
        const figures = () => JSON.stringify([existing.data.labels, existing.data.datasets.map(set => set.data)]);
        const before = figures(), sets = existing.data.datasets, next = config.data.datasets;
        existing.data.labels = config.data.labels;
        next.forEach((set, index) => {  // the same series object keeps its drawn points, so they can move
            if (!sets[index]) { sets.push(set); return; }
            Object.keys(sets[index]).forEach(key => { if (!(key in set)) delete sets[index][key]; });
            Object.assign(sets[index], set);
        });
        sets.length = next.length;
        if (config.options) {
            existing.options = config.options;
        }
        existing.update(figures() === before ? "none" : "change");
        return existing;
    }
    if (existing) {
        existing.destroy();
    }
    const seen = Boolean(canvas?.id) && chartsSeen.has(canvas.id);
    if (canvas?.id) chartsSeen.add(canvas.id);
    return new Chart(canvas, seen ? {...config, options: {...config.options, alfredSeen: true}} : config);
}

// `stays` is for the result of something the person did: the reload that follows must not take it away unread.
function upsertPageAlert(rootId, message, tone = "danger", stays = tone === "success") {
    const root = rootId ? document.getElementById(rootId) : null;
    if (!root) {
        return;
    }
    let alert = root.querySelector("[data-alfred-page-alert]");
    if (!alert) {
        alert = document.createElement("div");
        alert.dataset.alfredPageAlert = "true";
        alert.setAttribute("role", "alert");
        root.appendChild(alert);
    }
    alert.className = `alert alert-${tone} mt-4 mb-0`;
    alert.dataset.shownAt = stays ? String(Date.now()) : "0";
    alert.textContent = message;
}

function clearPageAlert(rootId) {
    const root = rootId ? document.getElementById(rootId) : null;
    const alert = root ? root.querySelector("[data-alfred-page-alert]") : null;
    if (alert && Date.now() - Number(alert.dataset.shownAt) > 15000) {
        alert.remove();
    }
}

// One send at a time: the form's button rests until the answer is in, so a second press or Enter cannot save the entry twice.
function whileSending(form, request) {
    const button = form.querySelector('[type="submit"]'), focused = document.activeElement === button;
    button.disabled = true;
    return request.finally(() => {
        button.disabled = false;
        if (focused && document.activeElement === document.body) button.focus({ preventScroll: true });
    });
}

function resolveElement(target) {
    if (!target) {
        return null;
    }
    if (typeof target === "string") {
        return document.getElementById(target);
    }
    return target instanceof Element ? target : null;
}

function setTextIfChanged(target, value) {
    const node = resolveElement(target);
    if (!node) {
        return;
    }
    const nextValue = String(value ?? "");
    if (node.textContent !== nextValue) {
        node.textContent = nextValue;
    }
}

function setHTMLIfChanged(target, html) {
    const node = resolveElement(target);
    if (!node) {
        return;
    }
    const nextHtml = String(html ?? "");
    if (node.innerHTML !== nextHtml && withoutButtonIcons(node).innerHTML !== nextHtml) {
        node.innerHTML = nextHtml;
    }
}

function setDisabledIfChanged(target, disabled) {
    const node = resolveElement(target);
    if (!node) {
        return;
    }
    const nextValue = Boolean(disabled);
    if (node.disabled !== nextValue) {
        node.disabled = nextValue;
    }
}

function syncSelectOptions(target, items, options = {}) {
    const select = resolveElement(target);
    if (!select) {
        return;
    }
    const previousValue = String(options.currentValue ?? select.value ?? "");
    const includeBlank = options.includeBlank !== false;
    const blankLabel = options.blankLabel ?? "";
    const preferredValue = String(options.preferredValue ?? "");
    const entries = Array.isArray(items) ? items : [];
    const optionHtml = [];
    if (includeBlank) {
        optionHtml.push(`<option value="">${escapeHtml(blankLabel)}</option>`);
    }
    entries.forEach(item => {
        const value = String(options.getValue ? options.getValue(item) : item?.value ?? "");
        const label = String(options.getLabel ? options.getLabel(item) : item?.label ?? value);
        optionHtml.push(`<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`);
    });
    setHTMLIfChanged(select, optionHtml.join(""));

    const candidateValues = new Set(entries.map(item => String(options.getValue ? options.getValue(item) : item?.value ?? "")));
    const fallbackValue = entries.length
        ? String(options.fallbackValue ?? (options.getValue ? options.getValue(entries[0]) : entries[0]?.value ?? ""))
        : "";
    const nextValue = candidateValues.has(previousValue)
        ? previousValue
        : (preferredValue && candidateValues.has(preferredValue) ? preferredValue : fallbackValue);
    if (select.value !== nextValue) {
        select.value = nextValue;
    }
    setDisabledIfChanged(select, Boolean(options.disableWhenEmpty && !entries.length));
}

function buildSingleFileFormData(form, fileFieldName, file) {
    const payload = new FormData(form);
    payload.delete(fileFieldName);
    payload.append(fileFieldName, file);
    return payload;
}

function uploadLogForPhase(phase) {
    switch (phase) {
        case "preparing":
            return "Preparing secure upload right now";
        case "uploading":
            return "Sending document to ALFRED now";
        case "processing":
            return "Waiting for parser response now";
        case "success":
            return "Upload finished, syncing workspace now";
        case "error":
            return "Upload failed, review status now";
        default:
            return "Preparing secure upload right now";
    }
}

function showUploadProgress(target, state = {}) {
    const host = resolveElement(target);
    if (!host) {
        return;
    }

    const percent = Math.max(0, Math.min(Math.round(Number(state.percent || 0)), 100));
    const current = Number(state.current || 1);
    const total = Math.max(1, Number(state.total || 1));
    const label = total > 1 ? `File ${current} of ${total}` : "Document upload";
    const log = state.log || uploadLogForPhase(state.phase);
    const spacingClasses = Array.from(host.classList).filter(className => /^m[trblxy]?-\d+$/.test(className));

    host.className = ["alfred-upload-progress-host", ...spacingClasses].join(" ").trim();
    host.innerHTML = `
        <div class="alfred-upload-progress" role="status" aria-live="polite">
            <div class="alfred-upload-progress-head">
                <span class="alfred-upload-progress-label">${escapeHtml(label)}</span>
                <span class="alfred-upload-progress-percent">${percent}%</span>
            </div>
            <div class="alfred-upload-progress-row">
                <div class="alfred-upload-progress-track">
                    <div class="alfred-upload-progress-bar" style="transform: scaleX(${percent / 100});"></div>
                </div>
                <div class="alfred-upload-progress-log">${escapeHtml(log)}</div>
            </div>
        </div>
    `;
}

function uploadJSON(url, options = {}) {
    return withPdfPassword(options.body, () => sendUpload(url, options));
}

function sendUpload(url, options) {
    const config = {
        method: options.method || "POST",
        headers: { ...(options.headers || {}) },
        body: options.body || null,
    };

    if (!(config.body instanceof FormData)) {
        return requestJSON(url, options);
    }

    if (!["GET", "HEAD", "OPTIONS", undefined].includes(config.method)) {
        config.headers["X-CSRFToken"] = getCookie("csrftoken");
    }

    beginGlobalProgress();
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open(config.method || "POST", url, true);
        xhr.withCredentials = true;
        Object.entries(config.headers).forEach(([key, value]) => {
            if (value != null) {
                xhr.setRequestHeader(key, value);
            }
        });

        options.onUploadState?.({ phase: "preparing", percent: 0 });

        xhr.upload.addEventListener("progress", event => {
            if (!event.lengthComputable) {
                return;
            }
            const percent = Math.max(1, Math.min(Math.round((event.loaded / Math.max(event.total, 1)) * 100), 100));
            options.onUploadState?.({
                phase: "uploading",
                percent,
                loaded: event.loaded,
                total: event.total,
            });
        });

        xhr.upload.addEventListener("load", () => {
            options.onUploadState?.({ phase: "processing", percent: 100 });
        });

        xhr.addEventListener("load", () => {
            let payload = {};
            try {
                payload = xhr.responseText ? JSON.parse(xhr.responseText) : {};
            } catch (_error) {
                payload = {};
            }
            if (xhr.status >= 200 && xhr.status < 300) {
                resolve(payload);
                return;
            }
            reject(Object.assign(new Error(payload.detail || payload.error || payload.message || "Request failed."), { code: payload.code }));
        });

        xhr.addEventListener("error", () => {
            reject(new Error("Request failed."));
        });

        xhr.addEventListener("abort", () => {
            reject(new Error("Upload was cancelled."));
        });

        xhr.send(config.body);
    }).finally(() => {
        endGlobalProgress();
    });
}

async function uploadFilesSequentially(files, uploadFile, options = {}) {
    const results = [];
    const items = Array.from(files || []).filter(Boolean);
    const total = items.length;
    const emitProgress = state => {
        if (typeof options.onProgress === "function") {
            options.onProgress({
                total,
                ...state,
                log: state.log || uploadLogForPhase(state.phase),
            });
        }
    };

    for (let index = 0; index < items.length; index += 1) {
        const file = items[index];
        emitProgress({
            phase: "preparing",
            current: index + 1,
            fileName: file.name,
            percent: Math.round((index / Math.max(total, 1)) * 100),
        });
        try {
            const data = await uploadFile(file, {
                index,
                total,
                reportProgress(progress = {}) {
                    const filePercent = Math.max(0, Math.min(Number(progress.percent || 0), 100));
                    const overallPercent = Math.round((((index) + (filePercent / 100)) / Math.max(total, 1)) * 100);
                    emitProgress({
                        phase: progress.phase || (filePercent >= 100 ? "processing" : "uploading"),
                        current: index + 1,
                        fileName: file.name,
                        percent: overallPercent,
                        filePercent,
                    });
                },
            });
            emitProgress({
                phase: "success",
                current: index + 1,
                fileName: file.name,
                percent: Math.round(((index + 1) / Math.max(total, 1)) * 100),
            });
            results.push({ file, ok: true, data });
        } catch (error) {
            emitProgress({
                phase: "error",
                current: index + 1,
                fileName: file.name,
                percent: Math.round(((index + 1) / Math.max(total, 1)) * 100),
            });
            results.push({ file, ok: false, error: error?.message || "Request failed." });
        }
    }
    return results;
}

function summarizeUploadBatch(results, options = {}) {
    const itemLabel = options.itemLabel || "file";
    const successVerb = options.successVerb || "processed";
    const succeeded = results.filter(result => result.ok);
    const failed = results.filter(result => !result.ok);
    const total = results.length;
    const label = `${itemLabel}${total === 1 ? "" : "s"}`;
    let message = `${succeeded.length}/${total} ${label} ${successVerb}.`;

    if (failed.length) {
        const failureDetails = failed
            .slice(0, 3)
            .map(result => `${result.file?.name || "File"}: ${result.error}`)
            .join(" | ");
        message += ` ${failed.length} failed.${failureDetails ? ` ${failureDetails}` : ""}`;
    }

    return {
        total,
        succeeded,
        failed,
        tone: failed.length ? (succeeded.length ? "warning" : "danger") : "success",
        message,
    };
}

function installUserDataResetAction() {
    const button = document.getElementById("settingsClearDataBtn");
    if (!button || button.dataset.bound === "true") {
        return;
    }

    button.dataset.bound = "true";
    button.addEventListener("click", () => {
        if (!window.confirm(getUiConfig("prompts.remove_data_confirm", "Remove all ALFRED data for this account, including uploaded documents and cached summaries? Your login stays active, and you can start fresh afterward."))) {
            return;
        }

        const originalLabel = button.textContent;
        button.disabled = true;
        button.textContent = "Removing...";

        fetchJSON("/api/users/profile/clear-data/", {
            method: "POST",
            body: JSON.stringify({}),
        })
            .then(data => {
                window.alert(data.detail || getUiConfig("prompts.remove_data_success", "Your ALFRED data has been removed."));
                window.location.assign(document.body.dataset.homeUrl || "/");
            })
            .catch(error => {
                window.alert(error.message || getUiConfig("prompts.remove_data_failure", "Could not remove your ALFRED data."));
            })
            .finally(() => {
                button.disabled = false;
                button.textContent = originalLabel;
            });
    });
}

function installMlRuntimeBanner() {
    const host = document.getElementById("alfredMlRuntimeBannerHost");
    if (!host || clientBackgroundTasksDisabled() || document.body.dataset.authenticated !== "true") {
        return;
    }

    fetchJSON("/api/ai/runtime-status/")
        .then(payload => {
            renderMlRuntimeBanner(host, payload || {});
        })
        .catch(() => {
            host.innerHTML = "";
        });
}

function renderMlRuntimeBanner(host, payload) {
    const canManage = Boolean(payload.can_manage);
    const setupState = String(payload.setup_state || "");
    const runtime = payload.runtime || {};
    const approval = payload.approval || {};
    const recommendedSteps = Array.isArray(payload.recommended_steps) ? payload.recommended_steps : [];
    const sklearnReady = Boolean(runtime.sklearn_ready);
    const showSklearnGuidance = Boolean(approval.granted && runtime.ready && !sklearnReady);

    if (!canManage || (setupState === "ready" && !showSklearnGuidance) || setupState === "disabled") {
        host.innerHTML = "";
        return;
    }

    const tone = (setupState === "runtime_blocked" || showSklearnGuidance) ? "warning" : "info";
    const title = setupState === "awaiting_approval"
        ? getUiConfig("ml_runtime.banner.approval_title", "ALFRED ML startup needs first-run approval")
        : getUiConfig("ml_runtime.banner.runtime_title", "ALFRED ML runtime needs attention");
    const body = setupState === "awaiting_approval"
        ? getUiConfig("ml_runtime.banner.approval_body", "Approve startup auto-training once. After that, ALFRED can run training automatically on future startups when the local runtime is healthy.")
        : getUiConfig("ml_runtime.banner.runtime_body", "Training can still use the built-in ALFRED fallback models, but scikit-learn-backed training needs the local Windows policy to allow its native files.");
    const approvalMeta = approval.granted
        ? `<div class="small muted mt-2">Approved by ${escapeHtml(approval.approved_by || "superuser")}${approval.approved_at ? ` on ${escapeHtml(formatDateTime(approval.approved_at))}` : ""}.</div>`
        : "";
    const runtimeMeta = runtime.reason
        ? `<div class="small muted mt-2"><strong>${escapeHtml(getUiConfig("ml_runtime.banner.runtime_detail_label", "Runtime detail"))}:</strong> ${escapeHtml(runtime.reason)}</div>`
        : "";
    const sklearnMeta = approval.granted
        ? `<div class="small muted mt-2"><strong>${escapeHtml(getUiConfig("ml_runtime.banner.sklearn_status_label", "Scikit-learn backend"))}:</strong> ${escapeHtml(sklearnReady ? "ready" : (runtime.sklearn_reason || "blocked or unavailable"))}</div>`
        : "";
    const steps = recommendedSteps.length
        ? `<ul class="mb-0 mt-2">${recommendedSteps.map(step => `<li>${escapeHtml(step)}</li>`).join("")}</ul>`
        : "";
    const sklearnDetails = `
        <details class="mt-2">
            <summary class="fw-semibold">${escapeHtml(getUiConfig("ml_runtime.banner.help_open_label", "Why scikit-learn?"))}</summary>
            <div class="small mt-2">${escapeHtml(getUiConfig("ml_runtime.banner.sklearn_body", "ALFRED prefers scikit-learn for classic tabular model training because it is stable, explainable, and well-suited for salary, risk, parser-confidence, and relationship-style estimators. If Windows blocks sklearn DLLs, Alfred falls back to lighter in-repo models so the app still works."))}</div>
        </details>
    `;
    const actions = `
        <div class="d-flex flex-wrap gap-2 mt-3">
            ${!approval.granted ? `<button type="button" class="btn btn-sm btn-primary" data-ml-runtime-action="approve">${escapeHtml(getUiConfig("ml_runtime.banner.approve_label", "Approve Auto-Training"))}</button>` : ""}
            ${approval.granted && runtime.ready ? `<button type="button" class="btn btn-sm btn-outline-primary" data-ml-runtime-action="run_now">${escapeHtml(getUiConfig("ml_runtime.banner.run_now_label", "Run Initial Training Now"))}</button>` : ""}
            ${approval.granted ? `<button type="button" class="btn btn-sm btn-outline-secondary" data-ml-runtime-action="revoke">${escapeHtml(getUiConfig("ml_runtime.banner.revoke_label", "Revoke Approval"))}</button>` : ""}
        </div>
    `;

    host.innerHTML = `
        <div class="alert alert-${tone} d-flex flex-column gap-2" data-ml-runtime-banner="true">
            <div class="fw-semibold">${escapeHtml(title)}</div>
            <div>${escapeHtml(body)}</div>
            ${approvalMeta}
            ${runtimeMeta}
            ${sklearnMeta}
            ${steps}
            ${sklearnDetails}
            ${actions}
        </div>
    `;
    host.querySelectorAll("[data-ml-runtime-action]").forEach(button => {
        if (button.dataset.bound === "true") {
            return;
        }
        button.dataset.bound = "true";
        button.addEventListener("click", () => handleMlRuntimeAction(button.dataset.mlRuntimeAction, host));
    });
}

function handleMlRuntimeAction(action, host) {
    const buttons = Array.from(host.querySelectorAll("[data-ml-runtime-action]"));
    buttons.forEach(button => {
        button.disabled = true;
    });
    fetchJSON("/api/ai/runtime-control/", {
        method: "POST",
        body: JSON.stringify({ action }),
    })
        .then(data => {
            if (data.detail) {
                window.alert(data.detail);
            }
            if (data.status) {
                renderMlRuntimeBanner(host, data.status);
            } else {
                return fetchJSON("/api/ai/runtime-status/").then(payload => renderMlRuntimeBanner(host, payload || {}));
            }
        })
        .catch(error => {
            window.alert(error.message || "Could not update ALFRED ML runtime settings.");
        })
        .finally(() => {
            buttons.forEach(button => {
                button.disabled = false;
            });
        });
}

function logClientIssue(issue = {}) {
    if (!document.querySelector(".alfred-layout")) {
        return Promise.resolve();
    }

    const payload = {
        module: issue.module || "frontend",
        category: issue.category || "visualization",
        scope: issue.scope || "",
        event_type: issue.eventType || issue.event_type || "client_issue",
        severity: issue.severity || "warning",
        document_id: issue.documentId || issue.document_id || null,
        file_name: issue.fileName || issue.file_name || "",
        message: issue.message || "Client issue logged.",
        payload: {
            page_context: document.body.dataset.shellMode || "unknown",
            ...(issue.payload || {}),
        },
    };

    const signature = JSON.stringify([
        payload.module,
        payload.category,
        payload.scope,
        payload.event_type,
        payload.message,
        payload.payload.page_context,
    ]);
    const now = Date.now();
    const lastSentAt = clientIssueRegistry.get(signature) || 0;
    if (now - lastSentAt < 15000) {
        return Promise.resolve();
    }
    clientIssueRegistry.set(signature, now);

    return fetch("/api/operational/logs/client/", {
        method: "POST",
        credentials: "same-origin",
        keepalive: true,
        headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": getCookie("csrftoken"),
        },
        body: JSON.stringify(payload),
    }).catch(() => {});
}

function installClientDiagnostics() {
    if (window.__alfredClientDiagnosticsInstalled || !document.querySelector(".alfred-layout")) {
        return;
    }
    window.__alfredClientDiagnosticsInstalled = true;

    window.addEventListener("error", event => {
        const target = event.target;
        if (target && target !== window) {
            logClientIssue({
                module: "frontend",
                category: "visualization",
                eventType: "asset_error",
                severity: "warning",
                message: `Asset failed to load: ${target.tagName || "unknown asset"}`,
            });
            return;
        }
        if (/^ResizeObserver loop/.test(event.message || "")) return;  // a late chart resize, not a fault
        logClientIssue({
            module: "frontend",
            category: "visualization",
            eventType: "runtime_error",
            severity: "error",
            message: event.message || "Unhandled client runtime error.",
            payload: {
                source: event.filename ? "browser-script" : "",
                line: event.lineno || 0,
                column: event.colno || 0,
            },
        });
    }, true);

    window.addEventListener("unhandledrejection", event => {
        logClientIssue({
            module: "frontend",
            category: "visualization",
            eventType: "promise_rejection",
            severity: "error",
            message: event.reason?.message || String(event.reason || "Unhandled promise rejection."),
        });
    });
}

installUserDataResetAction();
installMlRuntimeBanner();
installClientDiagnostics();
syncShellOffsets();
installInteractiveSurfaceMotion();
installNavAnchorPersistence();
// Server-rendered amounts carry the exact value; show them in the same rupee format as script-rendered ones.
document.querySelectorAll("[data-inr]").forEach(element => { element.textContent = formatCurrency(element.dataset.inr); });
window.addEventListener("resize", syncShellOffsets);

// Quick date ranges for finance filters: only fills From/To (YYYY-MM-DD) from today's date; totals always come from the server.
function dateRangePreset(preset, today = new Date()) {
    const iso = value => `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, "0")}-${String(value.getDate()).padStart(2, "0")}`;
    const starts = { month: new Date(today.getFullYear(), today.getMonth(), 1), quarter: new Date(today.getFullYear(), today.getMonth() - 2, 1),
        year: new Date(today.getFullYear(), 0, 1) };
    return starts[preset] ? { date_from: iso(starts[preset]), date_to: iso(today) } : { date_from: "", date_to: "" };
}

// A drawn button, checkbox or form names its action in data-do, and only an action its page listed here runs. Nothing is
// written into the HTML as code, so the page policy can refuse every injected handler.
const pageActions = new Map();
function onAction(handlers) {
    Object.entries(handlers).forEach(([name, run]) => pageActions.set(name, run));
}
["click", "change", "submit"].forEach(type => document.addEventListener(type, event => {
    const target = event.target.closest?.("[data-do]");
    if (!target || type !== (target.matches("form") ? "submit" : target.matches("input") ? "change" : "click")) return;
    pageActions.get(target.dataset.do)?.(target, event);
}));

window.Alfred = {
    onAction,
    dateRangePreset,
    setHTML,
    renderChart,
    checkLiveVersion: pollLiveVersion,
    formatRecordedMoney,
    fetchJSON,
    uploadJSON,
    formatCurrency,
    calcDetails,
    formatApproximate,
    approximateNote,
    showHomeCurrency,
    formatPercent,
    formatDate,
    formatDateTime,
    formatNumber,
    escapeHtml,
    safeHref,
    enableLiveRefresh,
    disableLiveRefresh,
    upsertPageAlert,
    clearPageAlert,
    whileSending,
    buildSingleFileFormData,
    showUploadProgress,
    lockLiveRefresh,
    logClientIssue,
    setDisabledIfChanged,
    setHTMLIfChanged,
    shouldPauseLiveRefresh,
    setTextIfChanged,
    syncSelectOptions,
    uploadFilesSequentially,
    summarizeUploadBatch,
    getUiConfig,
    setPageBusy,
    syncShellOffsets,
};
