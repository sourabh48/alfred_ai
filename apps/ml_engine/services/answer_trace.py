"""APP2-004 (owner 2026-12-03): "How I got this" for every Ask ALFRED answer, on the PC and the phone.

Built from what the answer path already records: who answered (ALFRED's own figures, this PC's model, or Gemini for a
public question), the sources it read, the steps it took, and the lines the number check removed. Nothing new is
computed or sent; this only describes the answer.
"""

KINDS = {
    "canonical_record": "your records", "canonical_financial_baseline": "your records", "owner_verified_statement": "a memory you saved",
    "public_web_result": "a web result", "statute_section": "a law section", "learned_public_answer": "an earlier public answer",
    "owner_approved_skill": "a skill you approved", "owner_confirmed_statement_record": "a bank statement",
    "owner_reviewed_document_record": "a reviewed document", "owner_correction": "a correction you gave",
    "retained_document_excerpt": "a file you stored", "owner_verified_public_statement": "a memory you marked Not private",
}
STEPS = {  # answers ALFRED works out itself, by grounding
    "instant_month_spend": "Added this month's rupee spends by category, the way Budgets does.",
    "instant_day_spend": "Added today's rupee spends by category, the way Budgets does.",
    "instant_week_spend": "Added this week's rupee spends (Monday to today) by category, the way Budgets does.",
    "instant_today": "Read today's date from this PC's clock and time zone.",
    "instant_weekday": "Worked out the weekday from the calendar.",
    "instant_days_until": "Counted the calendar days from today to that date.",
    "instant_in_week": "Checked the date against this week, Monday to Sunday.",
    "instant_income_tax": "Ran ALFRED's dated tax rules for that income, as the Tax page does: standard deduction, slabs, 87A rebate and marginal relief, surcharge, 4% cess.",
    "instant_budget": "Took this month's budget and subtracted what Budgets counts as spent.",
    "instant_next_emi": "Estimated each active loan's next due date from its last payment or start date.",
    "instant_bills_due": "Listed the EMIs, card payments and saved bills due in the next 7 days, and those already late.",
    "instant_goals": "Read each savings goal's target and what you recorded as saved.",
    "instant_trip": "Read the next steps of your saved trips.",
    "instant_briefing": "Built today's briefing from the same checks Home uses: reviews, yesterday's records, bills, reminders, alerts and trips.",
    "canonical_affordability": "Took your rupee bank balance less what you owe on cards, subtracted the price and compared the rest with six months of essential costs.",
    "canonical_affordability_later": "Added what your income leaves each month until then, subtracted the price and compared the rest with six months of essential costs.",
    "canonical_prepay": "Worked out the interest on your loan month by month with and without the prepayment, and compared the money left with six months of essential costs.",
}


def how(result):
    provider = result.get("provider")
    sources = [source for source in result.get("sources", []) if isinstance(source, dict)]
    grounding = result.get("grounding") or ""
    if provider == "local_evidence":
        brain = "ALFRED's own records, no AI model"
        steps = [STEPS.get(grounding) or ("Copied the figures from your canonical records, the same ones the pages use."
                                          if grounding.startswith("instant_") else "Copied the recorded values from the cited records.")]
    elif provider == "ollama":
        model = result.get("local_model")
        brain = "This PC's own model" + (f" ({model})" if isinstance(model, str) and model else "")
        steps = [f"Read {len(sources)} source{'s' if len(sources) != 1 else ''} on this PC.", "The model wrote the answer from them."]
    else:
        brain = "Gemini (Google), for a public question only" if provider == "gemini" else f"An outside service ({provider})"
        facts = sum(source.get("classification") == "owner_verified_public_statement" for source in sources)
        sent = " and public web or law text" if any(source.get("classification") in ("public_web_result", "statute_section") for source in sources) else ""
        steps = [f"Sent the public question{sent}" + (f", with {facts} saved fact{'s' if facts != 1 else ''} you marked Not private" if facts else "")
                 + ". None of your records, documents or chats went with it."]
    if result.get("web_search_text"):
        steps.insert(0, f"Searched the web for: {result['web_search_text']}")
    if result.get("cited_record_figures"):
        steps.append("Checked that each figure is recorded under that name in the record its line cites.")
    if result.get("narrative_withheld"):
        steps.append("The number check withheld the model's text, because its figures were not in the sources.")
    removed = [line for line in result.get("removed_lines", []) if isinstance(line, str)]
    if removed:
        steps.append(f"The number check removed {len(removed)} line{'s' if len(removed) != 1 else ''} with figures the sources do not show.")
    return {"brain": brain, "outside": provider not in ("local_evidence", "ollama", "mock"), "steps": steps,
            "sources": [{"ref": str(source.get("ref", "")), "kind": KINDS.get(source.get("classification"), "a source")}
                        for source in sources][:12],
            "removed": removed}
