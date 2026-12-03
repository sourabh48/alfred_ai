from apps.ml_engine.continual.tasks import run_global_training_cycle

__all__ = ["run_global_training_cycle"]
from alfred_ai.background import shared_task


@shared_task
def read_scan_task(user_id: int, identity: str):
    """DOC-07: read a held scan by local OCR in the worker, then store it encrypted like any other upload."""
    from django.contrib.auth import get_user_model
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.document_corpus import DocumentCorpus
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        return {"state": "missing"}
    return {"state": DocumentCorpus(memory_store()).read_scan(user, identity)["state"]}
