import logging
from pathlib import Path
import sqlite3

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Revoke expired private memory keys without printing memory contents.'

    def handle(self, **options):
        if not (Path(settings.ALFRED_MEMORY_DIR) / 'verified.sqlite3').exists():
            self.stdout.write('Expired memories revoked: 0')
            return
        try:
            from apps.ml_engine.services.persistent_memory import MemoryStore
            count = MemoryStore(settings.ALFRED_MEMORY_DIR).expire_all()
        except Exception as exc:
            from alfred_ai.services.api_errors import safe_error_details
            from apps.ml_engine.services.persistent_memory import set_aside_damaged
            if isinstance(exc, sqlite3.DatabaseError):
                try:
                    aside = set_aside_damaged(settings.ALFRED_MEMORY_DIR)
                except OSError:  # still open in another ALFRED process: the next run tries again
                    aside = None
                if aside:
                    logger.error('The private memory file is damaged. It was kept as %s and a new one will be started.', aside.name)
                    return
            error = safe_error_details(exc, 'Private memory cleanup is unavailable.', logger_name=__name__)
            raise CommandError('Private memory cleanup failed. Reference: ' + error['error_id']) from None
        self.stdout.write(f'Expired memories revoked: {count}')
