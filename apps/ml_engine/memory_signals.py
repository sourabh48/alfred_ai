"""Account deletion must revoke local memory independently of family membership."""
from pathlib import Path
from django.conf import settings
from django.db import transaction
from django.db.models.signals import pre_delete
from django.dispatch import receiver


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def revoke_deleted_owner(sender, instance, **kwargs):
    if (Path(settings.ALFRED_MEMORY_DIR) / 'verified.sqlite3').exists():
        from .services.persistent_memory import MemoryStore
        store = MemoryStore(settings.ALFRED_MEMORY_DIR)
        store.reset_owner(instance)
        store.clear_everyday(instance)
    from .services.persistent_memory import forget_in_damaged_files
    forget_in_damaged_files(instance, settings.ALFRED_MEMORY_DIR)
    from alfred_ai.services.upload_privacy import remove_unreferenced_files, stored_file_names
    from apps.users.services import forget_private_files
    forget_private_files(instance)
    uploads = stored_file_names(instance.pk)
    transaction.on_commit(lambda: remove_unreferenced_files(uploads))


@receiver(pre_delete, sender='expenses.StatementUpload')
@receiver(pre_delete, sender='investments.InvestmentImportDocument')
@receiver(pre_delete, sender='loans.LoanImportDocument')
def revoke_deleted_document(sender, instance, **kwargs):
    if (Path(settings.ALFRED_MEMORY_DIR) / 'verified.sqlite3').exists():
        from .services.persistent_memory import MemoryStore
        from .services.document_corpus import DocumentCorpus
        kind = {'expenses': 'expense', 'investments': 'investment', 'loans': 'loan'}[instance._meta.app_label]
        DocumentCorpus(MemoryStore(settings.ALFRED_MEMORY_DIR)).delete_source(instance.user, kind, instance.pk)
