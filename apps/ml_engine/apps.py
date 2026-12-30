from django.apps import AppConfig


class MlEngineConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.ml_engine"
    verbose_name = "ALFRED ML Engine"

    def ready(self):
        from . import memory_signals  # noqa: F401
        from .auto_training import bootstrap_startup_training
        from alfred_ai.services.local_models import refresh

        refresh()
        bootstrap_startup_training()
