from .behavior_signature import uneven, wide_gap


class Personalizer:

    def suggest_savings_strategy(self, signature):
        if uneven(signature):
            return "Set a fixed monthly budget, so a costly month shows early."
        if wide_gap(signature):
            return "Most months cost about the same, but at least one was far from the rest. Keep some room for a month like that."
        return "Your spending is steady from month to month, so next month's cost is easier to plan."

    def personalize_ai_tone(self, stress_level):
        if stress_level > 7:
            return "gentle"
        elif stress_level > 4:
            return "encouraging"
        else:
            return "energetic"

personalizer = Personalizer()
