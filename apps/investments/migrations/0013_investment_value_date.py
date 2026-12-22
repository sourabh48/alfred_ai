from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("investments", "0012_investment_coingecko_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="investment",
            name="value_date",
            field=models.DateField(blank=True, null=True),
        ),
    ]
