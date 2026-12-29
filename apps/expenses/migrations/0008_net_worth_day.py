import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("expenses", "0007_account_and_transaction_currency"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="NetWorthDay",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("day", models.DateField()),
                ("owned", models.DecimalField(decimal_places=2, max_digits=20, null=True)),
                ("owed", models.DecimalField(decimal_places=2, max_digits=20, null=True)),
                ("missing", models.JSONField(default=list)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="net_worth_days", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["day"],
                "constraints": [models.UniqueConstraint(fields=("user", "day"), name="unique_net_worth_day")],
            },
        ),
    ]
