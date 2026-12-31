from __future__ import annotations

from alfred_ai.services.live_version import data_version
from alfred_ai.services.ui_config import load_ui_config

# ALFRED 2.0 modules (owner reference sheet 2026-12-17): path prefix -> (module key, group, page label, Font Awesome icon).
# Longest prefix wins; the Command Centre ("/") shows no breadcrumb because it is the top.
MODULES = (
    ("/ai/insights/", "assistant", "Assistant", "Ask ALFRED", "wand-magic-sparkles"),
    ("/data-sources/", "finance", "Money", "Add your data", "cloud-arrow-up"),
    ("/dashboard/", "finance", "Money", "Money overview", "chart-pie"),
    ("/expenses/", "finance", "Money", "Spending and accounts", "receipt"),
    ("/budgets/", "goals", "Money", "Budgets and goals", "bullseye"),
    ("/bills/", "wealth", "Money", "Bills", "file-invoice-dollar"),
    ("/loans/", "loans", "Money", "Loans and cards", "hand-holding-dollar"),
    ("/investments/", "investments", "Money", "Investments", "arrow-trend-up"),
    ("/recommendations/", "wealth", "Money", "Recommendations", "lightbulb"),
    ("/tax-optimizer/", "tax", "Money", "Taxes", "file-invoice"),
    ("/risk/", "wealth", "Money", "Risk radar", "shield-halved"),
    ("/reports/", "finance", "Money", "Reports", "chart-line"),
    ("/mobility/", "travel", "Life", "Travel", "plane"),
    ("/bike-service/", "vehicle", "Life", "Vehicles", "motorcycle"),
    ("/career/", "career", "Life", "Career", "briefcase"),
    ("/family/", "family", "Life", "Family", "people-roof"),
    ("/household/", "family", "At home", "Household", "key"),
    ("/household/kitchen/", "family", "At home", "Kitchen", "utensils"),
    ("/household/lists/", "family", "At home", "Home lists", "list-check"),
    ("/household/shopping/", "family", "At home", "Shopping", "tag"),
    ("/household/notes/", "family", "At home", "Notes", "note-sticky"),
    ("/rights/", "family", "At home", "Rights and safety", "scale-balanced"),
    ("/publishing/", "family", "Life", "Publishing desk", "pen-nib"),
    ("/behavioral/", "family", "Life", "Mood and habits", "face-smile"),
    ("/relationship/", "family", "Life", "Relationship", "heart"),
    ("/documents/", "documents", "Files", "Documents", "folder-open"),
    ("/briefing/", "assistant", "Today", "Briefing", "newspaper"),
    ("/research/", "assistant", "Today", "Research", "magnifying-glass"),
    ("/automations/", "system", "System", "Automations", "bolt"),
    ("/display/", "system", "System", "Wall display", "display"),
    ("/settings/diagnostics/", "system", "System", "App health", "heart-pulse"),
    ("/settings/", "system", "System", "Settings", "gear"),
    ("/project-details/", "system", "System", "Project details", "diagram-project"),
    ("/design-system/", "system", "System", "Design system", "swatchbook"),
)


def module_for(path: str):
    found = max((row for row in MODULES if path.startswith(row[0])), key=lambda row: len(row[0]), default=None)
    if not found:
        return None
    prefix, key, group, label, icon = found
    return {"key": key, "group": group, "label": label, "icon": icon, "url": prefix}


# Finance pages say when the person's own records last changed (model, time field); edits, not market freshness.
FRESHNESS = {
    "finance": ("apps.expenses.models", "Expense", "timestamp"),
    "loans": ("apps.loans.models", "Loan", "updated_at"),
    "investments": ("apps.investments.models", "Investment", "updated_at"),
    "goals": ("apps.budgets.models", "SavingsGoal", "updated_at", "Budget"),  # plans have no change time: hide the label, never "No records"
}


def record_freshness(user, key):
    """Latest change to this person's own records for a finance module, or None where there is nothing to say."""
    from importlib import import_module
    from django.db.models import Max
    if key not in FRESHNESS or not getattr(user, "is_authenticated", False):
        return None
    module, model, field, *undated = FRESHNESS[key]
    models = import_module(module)
    latest = getattr(models, model).objects.filter(user=user).aggregate(at=Max(field))["at"]
    if latest is None and any(getattr(models, name).objects.filter(user=user).exists() for name in undated):
        return None
    return {"at": latest}


def global_ui_config(request):
    module = module_for(getattr(request, "path", "") or "")
    if module:
        module["freshness"] = record_freshness(getattr(request, "user", None), module["key"])
    user = getattr(request, "user", None)
    return {
        "ui_config": load_ui_config(),
        "live_version": lambda: data_version(user) if getattr(user, "is_authenticated", False) else "",  # read only by base.html
        "alfred_module": module,
    }
