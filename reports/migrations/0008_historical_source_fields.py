from django.db import migrations, models
import django.core.validators


class Migration(migrations.Migration):

    dependencies = [
        ("reports", "0007_alter_accidentreport_accident_cause"),
    ]

    operations = [
        migrations.AddField(
            model_name="accidentreport",
            name="coverage_zone_label",
            field=models.CharField(
                blank=True,
                help_text="Libellé historique tel que fourni par la source (dans/hors zone).",
                max_length=30,
                verbose_name="zone de couverture historique",
            ),
        ),
        migrations.AddField(
            model_name="accidentreport",
            name="historical_photo_count",
            field=models.PositiveSmallIntegerField(
                blank=True,
                null=True,
                validators=[django.core.validators.MaxValueValidator(500)],
                verbose_name="nombre historique de photos",
            ),
        ),
        migrations.AddField(
            model_name="accidentreport",
            name="historical_source_file",
            field=models.CharField(
                blank=True,
                max_length=255,
                verbose_name="fichier source historique",
            ),
        ),
    ]
