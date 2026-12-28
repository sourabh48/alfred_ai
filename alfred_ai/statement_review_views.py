from django.contrib.auth.decorators import login_required
from django.db import OperationalError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from apps.expenses.models import BankAccount, StatementUpload
from apps.expenses.money import expense_money
from apps.expenses.services import record_check
from apps.expenses.services.statement_review import (
    StatementReviewConflict, confirm_statement, edit_statement_preview, statement_preview,
)


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def statement_review_view(request, pk):
    upload = get_object_or_404(StatementUpload, pk=pk, user=request.user)
    error = ''
    response_status = 200
    try:
        page = int(request.POST.get('page', request.GET.get('page', '1')))
        preview = statement_preview(upload, page=page)
    except (ValueError, TypeError):
        preview = None
        error = 'No current preview is available. Retry this source from Documents.'
        response_status = 409
    if request.method == 'POST' and preview:
        try:
            edits = []
            for row in preview['rows']:
                edit = {'index': row['index']}
                for field in ('amount', 'closing_balance', 'transaction_date', 'direction'):
                    name = f"row-{row['index']}-{field}"
                    value = request.POST.get(name, '')
                    current = row[field]
                    if field in ('amount', 'closing_balance'):
                        value = None if value == '' and field == 'closing_balance' else str(expense_money(value))
                        current = None if current is None else str(expense_money(current))
                    if value != current:
                        edit[field] = value
                if len(edit) > 1:
                    edits.append(edit)
            account_number = request.POST.get('account_number', '')
            if request.POST.get('action') == 'confirm' and not edits and account_number == preview['account_number']:
                if request.POST.get('reviewed') != 'yes':
                    raise ValueError()
                confirm_statement(upload, token=request.POST.get('token'))
            else:
                edit_statement_preview(upload, revision=int(request.POST.get('revision', '-1')),
                                       edits=edits, account_number=account_number)
            return redirect(f'/expenses/uploads/{pk}/review/?page={page}')
        except (StatementReviewConflict, OperationalError):
            error = 'The preview or account changed. Your input is preserved below; reload and review before confirming.'
            response_status = 409
        except (ValueError, TypeError):
            error = 'Check the account, row values and review checkbox. Save corrections before confirming.'
            response_status = 400
        for row in preview['rows']:
            for field in ('amount', 'closing_balance', 'transaction_date', 'direction'):
                row[field] = request.POST.get(f"row-{row['index']}-{field}", row[field])
        preview['account_number'] = request.POST.get('account_number', preview['account_number'])
        preview['can_confirm'] = False
    suggested = ''
    if preview and not preview['account_number'] and preview['state'] == 'pending':
        # Audit V2: duplicates are checked per account, so a statement with no account number showed every row as New.
        # With exactly one bank account, offer it; the person still saves (which re-checks duplicates) and confirms.
        accounts = list(BankAccount.objects.filter(user=request.user, is_active=True).values_list('account_number', flat=True)[:2])
        if len(accounts) == 1:
            suggested = preview['account_number'] = accounts[0]
    return render(request, 'expenses/statement_review.html', {'upload': upload, 'preview': preview,
        'review_error': error, 'suggested_account': suggested}, status=response_status)


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def record_check_view(request, pk):
    upload = get_object_or_404(StatementUpload, pk=pk, user=request.user)
    context, response_status = {'upload': upload}, 200
    try:
        if request.method == 'POST':
            context['done'] = record_check.apply(upload, token=request.POST.get('token'), parts=request.POST.getlist('parts'),
                                                 categories=request.POST.getlist('categories'))
            upload.refresh_from_db()
    except (ValueError, OperationalError, ValidationError) as error:
        context['check_error'] = str(error) if isinstance(error, record_check.RecordCheckError) else 'Nothing was changed. Try again in a moment.'
        response_status = 409
    try:
        context['result'] = record_check.compare(upload)
    except (ValueError, OSError) as error:
        context.setdefault('check_error', str(error) if isinstance(error, record_check.RecordCheckError) else 'This statement could not be read again.')
        response_status = 409
    return render(request, 'expenses/record_check.html', context, status=response_status)
