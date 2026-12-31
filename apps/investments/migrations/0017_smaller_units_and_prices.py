from django.db import migrations, models


class Migration(migrations.Migration):
    """Room for a hundred-millionth of a coin and for coins priced far below a paisa. Every stored figure keeps its value."""

    dependencies = [("investments", "0016_instalment_cost")]

    operations = [
        migrations.AlterField(model_name="investment", name="units", field=models.DecimalField(blank=True, decimal_places=8, max_digits=22, null=True)),
        migrations.AlterField(model_name="investment", name="nav", field=models.DecimalField(blank=True, decimal_places=10, max_digits=24, null=True)),
    ]
