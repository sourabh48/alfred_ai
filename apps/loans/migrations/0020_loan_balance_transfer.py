import apps.loans.money
# A loan moved to another lender records what closed the old loan and the top-up. Expand-only: existing rows stay null.
from django.db import migrations


def preserve_transfers(apps, schema_editor):
    rows = apps.get_model('loans', 'loan').objects.using(schema_editor.connection.alias)
    if rows.exclude(transferred_balance=None).exists():
        raise RuntimeError('Restore the verified pre-migration backup before removing recorded loan transfers.')


class Migration(migrations.Migration):

    dependencies = [
        ('loans', '0019_credit_card_statements'),
    ]

    operations = [
        migrations.AddField(
            model_name='loan',
            name='top_up_amount',
            field=apps.loans.money.LoanMoneyField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
        migrations.AddField(
            model_name='loan',
            name='transferred_balance',
            field=apps.loans.money.LoanMoneyField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
        # After AddField so that on reverse the guard runs first, while the columns still exist.
        migrations.RunPython(migrations.RunPython.noop, preserve_transfers),
    ]
