from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("reports", "0008_historical_source_fields"),
    ]

    operations = [
        migrations.AlterField(
            model_name="accidentreport",
            name="is_anonymous",
            field=models.BooleanField(default=True, verbose_name="signalement anonyme"),
        ),
    ]
