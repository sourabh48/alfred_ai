from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("investments", "0014_investment_instalments"),
    ]

    operations = [
        migrations.AddField(
            model_name="investment",
            name="matures_on",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="investment",
            name="asset_type",
            field=models.CharField(choices=[
                ("equity", "Equity"), ("debt", "Debt"), ("gold", "Gold"), ("reit", "REIT"), ("mutual_fund", "Mutual Fund"), ("crypto", "Crypto"),
                ("cash", "Cash / Liquid"), ("fixed_deposit", "Fixed Deposit"), ("epf", "EPF"), ("ppf", "PPF"), ("nps", "NPS"),
            ], max_length=20),
        ),
    ]
