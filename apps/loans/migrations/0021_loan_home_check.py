# A home whose loan was closed early did not count in net worth before this version. It is asked about, never added silently.
from django.db import migrations, models


def ask_about_closed_homes(apps, schema_editor):
    apps.get_model("loans", "Loan").objects.using(schema_editor.connection.alias).filter(
        loan_type="home", status="foreclosed").exclude(closure_reason="home_sold").update(home_check="ask")


def preserve_answers(apps, schema_editor):
    if apps.get_model("loans", "Loan").objects.using(schema_editor.connection.alias).filter(home_check__in=("own", "same")).exists():
        raise RuntimeError("Restore the verified pre-migration backup before removing recorded answers about a home.")


class Migration(migrations.Migration):

    dependencies = [("loans", "0020_loan_balance_transfer")]

    operations = [
        migrations.AddField(model_name="loan", name="home_check", field=models.CharField(blank=True, choices=[("ask", "Not answered yet"), ("own", "Still owned"), ("same", "Same home as a newer loan")], default="", max_length=4)),
        migrations.RunPython(ask_about_closed_homes, preserve_answers),
    ]
