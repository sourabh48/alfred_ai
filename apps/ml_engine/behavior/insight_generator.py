from .behavior_signature import uneven


class InsightGenerator:

    def generate_insights(self, signature, anomalies):
        insights = []

        if anomalies.get("expense_spike"):
            insights.append("You had a sudden expense spike. Let's review your categories.")

        if signature["stress_avg"] > 6:
            insights.append("Stress levels rising. Consider reducing workload or spending.")

        if uneven(signature):
            insights.append("Your spending changes a lot from month to month.")

        return insights

insight_generator = InsightGenerator()
