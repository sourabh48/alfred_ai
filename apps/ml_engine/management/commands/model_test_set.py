"""ASSIST2-009: score installed local models on ALFRED's synthetic test set and keep the scores for Settings."""
from django.core.management.base import BaseCommand, CommandError

from alfred_ai.services.local_models import installed
from apps.ml_engine.services import model_test_set
from apps.ml_engine.services.hybrid_intelligence import OllamaReasoner
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable


class Command(BaseCommand):
    help = "Ask each chosen local model ALFRED's 50 synthetic questions and save its score. Reads no personal data."

    def add_arguments(self, parser):
        parser.add_argument("models", nargs="+", help="Installed Ollama model names to test.")

    def handle(self, **options):
        try:
            names = installed()
        except EmbeddingUnavailable as error:
            raise CommandError("The local AI on this PC is not answering.") from error
        missing = [name for name in options["models"] if name not in names]
        if missing:
            raise CommandError(f"Not installed here: {', '.join(missing)}")
        for name in options["models"]:
            reasoner = OllamaReasoner()
            reasoner.model = name
            result = model_test_set.run(reasoner)
            model_test_set.save(result)
            kinds = ", ".join(f"{kind} {row['passed']}/{row['total']}" for kind, row in result["by_kind"].items())
            self.stdout.write(f"{name}: {result['passed']}/{result['total']} in {result['seconds']} s ({kinds})")
