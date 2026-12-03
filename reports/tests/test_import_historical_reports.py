import csv
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path

from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from reports.models import AccidentReport, REFERENCE_SEQUENCE


CSV_HEADER = [
    "Référence", "Date de l'accident", "Heure", "Type d'accident",
    "Cause de l'accident", "Gravité", "Statut", "Mode", "Latitude", "Longitude",
    "Zone de couverture", "Véhicules impliqués (approx.)", "Blessés", "Décès",
    "Description", "Photos (nombre)", "Signalé le", "Modifié le", "Traité le",
    "Donnée de démonstration",
]


class HistoricalImportTests(TestCase):
    def _write_source(self, directory):
        path = Path(directory) / "historique.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_HEADER, delimiter=";")
            writer.writeheader()
            writer.writerow({
                "Référence": "ACC-2026-000040",
                "Date de l'accident": "2026-03-10",
                "Heure": "15:35",
                "Type d'accident": "Collision",
                "Cause de l'accident": "Vitesse excessive",
                "Gravité": "Moyenne",
                "Statut": "Vérifié",
                "Mode": "Anonyme",
                "Latitude": "6.127922",
                "Longitude": "1.237910",
                "Zone de couverture": "Dans la zone",
                "Véhicules impliqués (approx.)": "2",
                "Blessés": "1",
                "Décès": "0",
                "Description": "",
                "Photos (nombre)": "0",
                "Signalé le": "2026-10-11 15:37",
                "Modifié le": "2026-10-11 15:51",
                "Traité le": "2026-10-11 15:51",
                "Donnée de démonstration": "Non",
            })
        return path

    def test_importe_sans_fabriquer_donnees_et_preserve_dates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_source(directory)
            call_command("import_historical_reports", source=str(path), stdout=StringIO())
            report = AccidentReport.objects.get(reference="ACC-2026-000040")
            self.assertEqual(report.accident_date.isoformat(), "2026-03-10")
            self.assertEqual(report.accident_time.strftime("%H:%M"), "15:35")
            self.assertEqual(report.created_at.strftime("%Y-%m-%d %H:%M"), "2026-10-11 15:37")
            self.assertEqual(report.updated_at.strftime("%Y-%m-%d %H:%M"), "2026-10-11 15:51")
            self.assertEqual(report.verified_at.strftime("%Y-%m-%d %H:%M"), "2026-10-11 15:51")
            self.assertEqual(round(report.latitude, 6), 6.127922)
            self.assertEqual(round(report.longitude, 6), 1.237910)
            self.assertTrue(report.is_anonymous)
            self.assertIsNone(report.user)
            self.assertFalse(report.is_demo)

    def test_import_synchronise_la_sequence_des_references(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT setval(%s, 1, true)", [REFERENCE_SEQUENCE])

        with tempfile.TemporaryDirectory() as directory:
            path = self._write_source(directory)
            call_command("import_historical_reports", source=str(path), stdout=StringIO())

        report = AccidentReport.objects.create(
            accident_type="COLLISION",
            accident_date=timezone.localdate() - timedelta(days=1),
            accident_time="14:30",
            location=Point(1.2314, 6.1725, srid=4326),
        )
        self.assertEqual(report.reference, f"ACC-{timezone.localdate().year}-000041")

    def test_reexecution_ne_cree_pas_de_doublon(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_source(directory)
            call_command("import_historical_reports", source=str(path), stdout=StringIO())
            call_command("import_historical_reports", source=str(path), stdout=StringIO())
            self.assertEqual(AccidentReport.objects.filter(reference="ACC-2026-000040").count(), 1)
