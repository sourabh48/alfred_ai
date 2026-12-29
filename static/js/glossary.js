// Plain-language help for finance terms (owner brief 2026-12-18). A small "?" button follows a metric label or table
// header that names a term; hover or keyboard focus shows what it means. Wording only: no figure is read or worked out here.
(() => {
    const TERMS = [
        [/\bEMIs, share of income\b/i, "EMIs, share of income: how much of your monthly income your loan EMIs take. Lenders often prefer it under about 40%."],
        [/\bfixed costs\b/i, "Fixed costs: rent and loan EMIs, which you must pay every month whatever else you spend."],
        [/\bEMIs?\b/i, "EMI (equated monthly instalment): the fixed amount you pay each month on a loan. It covers interest and part of the principal."],
        [/\bnet worth\b/i, "Net worth: everything you own (money in accounts, investments, other assets) minus everything you owe (loans, card dues)."],
        [/\bSIPs?\b/, "SIP (systematic investment plan): a fixed amount invested in a mutual fund on a set date every month."],
        [/\bNAV\b/, "NAV (net asset value): the price of one unit of a mutual fund on a given day."],
        [/\bforeclos/i, "Foreclosure: paying off a whole loan before its last instalment. Lenders may charge a fee for it."],
        [/\bprepay/i, "Prepayment: paying part of a loan early, on top of the EMI. It lowers the balance and the interest still to pay."],
        [/\bprincipal\b/i, "Principal: the amount you borrowed, or what is still left of it, not counting interest."],
        [/\boutstanding\b/i, "Outstanding: what you still owe on a loan or card today."],
        [/\bloan balance\b/i, "Loan balance: what is still owed on your loans, from the balance you saved or estimated from the repayment plan."],
        [/\btenure\b/i, "Tenure: how long a loan runs, usually in months."],
        [/\binterest rate\b/i, "Interest rate: the yearly percentage a lender charges on what you owe."],
        [/\bmoney out\b/i, "Money out: everything that left your accounts in the period: spending, loan payments, investments and card bills. Moves between your own accounts are not counted."],
        [/\bcash ?flow\b/i, "Cash flow: money coming in minus money going out over a period."],
        [/\bemergency fund\b/i, "Emergency fund: savings kept aside for surprises, often three to six months of expenses."],
        [/\ballocation\b/i, "Allocation: how your investments are split between kinds such as equity, debt and gold."],
        [/\binflation\b/i, "Inflation: how fast prices rise each year, which lowers what the same money can buy."],
        [/\butili[sz]ation\b/i, "Card utilisation: how much of a card's limit you are using. Staying low helps your credit record."],
    ];
    const LABELS = ".metric-kicker, .data-label, .panel-eyebrow, .cc-stat-label, .expense-filter-summary-label, thead th";
    let tip, owner, uid = 0;
    const find = text => TERMS.find(([pattern]) => pattern.test(text));
    function ensureTip() {
        if (tip) return tip;
        tip = Object.assign(document.createElement("div"), { id: "termTip", className: "term-tip-bubble", role: "tooltip", hidden: true });
        document.body.append(tip);
        return tip;
    }
    function show(button) {
        owner = button; ensureTip().textContent = button.dataset.termText; tip.hidden = false;
        button.setAttribute("aria-describedby", "termTip");
        const box = button.getBoundingClientRect(), width = Math.min(300, innerWidth - 16);
        tip.style.width = `${width}px`;
        tip.style.left = `${Math.max(8, Math.min(box.left + box.width / 2 - width / 2, innerWidth - width - 8))}px`;
        const below = box.bottom + 8, height = tip.offsetHeight;
        tip.style.top = `${below + height > innerHeight - 8 ? Math.max(8, box.top - height - 8) : below}px`;
    }
    function hide() { if (tip) tip.hidden = true; owner?.removeAttribute("aria-describedby"); owner = null; }
    function decorate(root) {
        root.querySelectorAll(LABELS).forEach(label => {
            if (label.dataset.termChecked === label.textContent) return;
            label.dataset.termChecked = label.textContent;
            if (label.querySelector(".term-tip") || label.closest("label, button, a, .term-tip-off")) return;
            const match = find(label.textContent);
            if (!match) return;
            const button = Object.assign(document.createElement("button"), { type: "button", className: "term-tip" });
            button.dataset.termText = match[1];
            button.id = `termTipButton${++uid}`;
            button.setAttribute("aria-label", `What does ${label.textContent.trim()} mean?`);
            button.innerHTML = '<i class="fa-regular fa-circle-question" aria-hidden="true"></i>';
            label.append(button);
            label.dataset.termChecked = label.textContent;
        });
    }
    document.addEventListener("DOMContentLoaded", () => {
        const main = document.querySelector("main");
        if (!main) return;
        decorate(main);
        let queued = false;
        new MutationObserver(() => {
            if (queued) return;
            queued = true;
            requestAnimationFrame(() => { queued = false; decorate(main); });
        }).observe(main, { childList: true, subtree: true });
        main.addEventListener("mouseover", event => { const button = event.target.closest?.(".term-tip"); if (button) show(button); });
        main.addEventListener("mouseout", event => { if (event.target.closest?.(".term-tip") && !event.relatedTarget?.closest?.(".term-tip")) hide(); });
        main.addEventListener("focusin", event => { const button = event.target.closest?.(".term-tip"); button ? show(button) : hide(); });
        main.addEventListener("focusout", event => { if (event.target.closest?.(".term-tip")) hide(); });
        main.addEventListener("click", event => { const button = event.target.closest?.(".term-tip"); if (button) { event.preventDefault(); owner === button && !tip.hidden ? hide() : show(button); } });
        document.addEventListener("keydown", event => { if (event.key === "Escape" && owner) hide(); });
        main.addEventListener("scroll", hide, { passive: true, capture: true });
    });
})();
