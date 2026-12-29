from django.db import migrations

import apps.investments.money


class Migration(migrations.Migration):

    dependencies = [
        ("investments", "0015_deposits_and_maturity"),
    ]

    operations = [
        migrations.AddField(
            model_name="investmentinstalment",
            name="cost",
            field=apps.investments.money.InvestmentMoneyField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
    ]
