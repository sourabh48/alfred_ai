import numpy as np

STEADY_UP_TO = 0.35  # month-to-month variation as a share of a typical month; the habit cards and the advice share it
GAP_UP_TO = 0.55  # costliest month minus cheapest, as a share of a typical month


def uneven(signature) -> bool:
    return signature["expense_volatility"] > STEADY_UP_TO * max(signature["avg_expense"], 1)


def wide_gap(signature) -> bool:
    return signature["spike_factor"] > GAP_UP_TO * max(signature["avg_expense"], 1)

class BehavioralSignature:

    def generate_signature(self, expense_history, stress_history):
        sig = {
            "avg_expense": float(np.mean(expense_history)) if len(expense_history) else 0,
            "expense_volatility": float(np.std(expense_history)) if len(expense_history) else 0,
            "stress_avg": float(np.mean(stress_history)) if len(stress_history) else 0,
            "spike_factor": float(np.max(expense_history) - np.min(expense_history)) if len(expense_history) else 0
        }
        return sig

    def compare_signatures(self, old_sig, new_sig):
        diffs = {}
        for key in old_sig:
            diffs[key] = float(new_sig[key] - old_sig[key])
        return diffs

behavior_signature = BehavioralSignature()
