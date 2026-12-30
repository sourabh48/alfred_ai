"""Signed-in local diagnostics; inference runs only after an explicit CSRF-protected POST."""
from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .services import data_boundary
from .services.local_diagnostics import benchmark_local_ai
from .services.native_readiness import native_readiness_snapshot


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def diagnostics_view(request):
    snapshot = native_readiness_snapshot()
    checks = [dict(item, state='running' if item['ready'] else 'requires_user_action') for item in snapshot['checks']]
    research_failures = 0
    try:
        executor = MigrationExecutor(connection)
        pending = len(executor.migration_plan(executor.loader.graph.leaf_nodes()))
        checks.append(dict(label='Your records file', state='requires_user_action' if pending else 'running',
                           detail=f'{pending} change(s) to your database are waiting.' if pending else 'Your database matches this version of ALFRED.',
                           manual_task='Make a backup, then restart ALFRED to finish the update.' if pending else ''))
        if not pending:
            research_failures = request.user.research_searches.exclude(error="").count()
    except Exception:
        checks.append(dict(label='Your records file', state='error', detail='It could not be checked.',
                           manual_task='Keep your data folder and backups as they are, and restart ALFRED.'))
    from apps.ml_engine.services.persistent_memory import damaged_files
    damaged = damaged_files(settings.ALFRED_MEMORY_DIR)
    if damaged:
        path, when = damaged[0]
        checks.append(dict(label='Your saved chats and memories', state='requires_user_action',
                           detail=f'The file that holds them was damaged on {when:%d %B %Y}. ALFRED kept it as {path.name} and started a new, empty one. '
                                  'Your money records are in another file and are not affected.',
                           manual_task='To get older chats and memories back, restore a backup from before that day. Nothing was deleted.'))
    for item in checks:
        item['state_label'] = {'running': 'Working', 'error': 'Not checked'}.get(item['state'], 'Needs you')
    error = ''
    results = None
    from apps.ml_engine.services.model_test_set import scorecard, start_scorecard
    scorecard_note = ''
    if request.method == 'POST' and request.POST.get('action') == 'scorecard':  # APP2-009
        started = start_scorecard(request.user, gemini=request.POST.get('gemini') == 'on')
        scorecard_note = ('Started. It asks 100 made-up questions and can take several minutes; open this page again to see the scores.'
                          if started else 'A test is already running. Come back later.')
    elif request.method == 'POST':
        try:
            acquired = cache.add('native:diagnostics:inference', True, timeout=60)
        except Exception:
            acquired = False
        if acquired:
            results = benchmark_local_ai()
        else:
            error = 'A test was started a moment ago. Wait one minute and try again.'
    response = render(request, 'settings/diagnostics.html', {
        'checks': checks, 'all_working': all(item['state'] == 'running' for item in checks), 'inference': results, 'diagnostic_error': error,
        'research_failures': research_failures,
        'scorecard': scorecard(),
        'scorecard_note': scorecard_note,
        'chat_model': settings.ALFRED_MEMORY_OLLAMA_MODEL,
        'data_boundary': data_boundary.report(request.user),
        'database_path': str(Path(connection.settings_dict['NAME']).resolve()) if request.user.is_superuser else '',
        'native_runtime': getattr(settings, 'ALFRED_NATIVE_RUNTIME', False),
    })
    return response
