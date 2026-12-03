import csv
from datetime import datetime
from pathlib import Path

from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from reports.choices import AccidentCause, AccidentType, ReportStatus, Severity
from reports.models import AccidentReport, REFERENCE_SEQUENCE


TYPE_MAP = {
    "Collision": AccidentType.COLLISION,
    "Renversement": AccidentType.ROLLOVER,
    "Sortie de voie": AccidentType.RUN_OFF_ROAD,
    "Perte de contrôle": AccidentType.LOSS_OF_CONTROL,
    "Accident à une intersection": AccidentType.INTERSECTION,
    "Carambolage / multi-collision": AccidentType.PILEUP,
    "Accident impliquant un piéton": AccidentType.PEDESTRIAN,
    "Autre": AccidentType.OTHER,
}

CAUSE_MAP = {
    "Vitesse excessive": AccidentCause.EXCESSIVE_SPEED,
    "Non-respect des règles": AccidentCause.RULE_VIOLATION,
    "Conduite sous l'emprise des stupéfiants et de l'alcool": AccidentCause.IMPAIRED_DRIVING,
    "Défaillance mécanique": AccidentCause.MECHANICAL_FAILURE,
    "Mauvaises conditions météorologiques et état de la chaussée": AccidentCause.WEATHER_AND_ROAD_CONDITIONS,
}

SEVERITY_MAP = {
    "Faible": Severity.LOW,
    "Moyenne": Severity.MEDIUM,
    "Grave": Severity.SEVERE,
    "Très grave": Severity.CRITICAL,
}

STATUS_MAP = {
    "En attente": ReportStatus.PENDING,
    "Vérifié": ReportStatus.VERIFIED,
    "Rejeté": ReportStatus.REJECTED,
}


class Command(BaseCommand):
    help = "Importe fidèlement un CSV historique ACCIMAP sans créer de doublon ni écraser une référence existante."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            default="data/historical/accimap_signalements_2026-10-12.csv",
            help="Chemin du fichier CSV historique.",
        )

    def handle(self, *args, **options):
        source = Path(options["source"])
        if not source.is_absolute():
            source = Path.cwd() / source
        if not source.is_file():
            raise CommandError(f"Fichier historique introuvable : {source}")

        detected = 0
        imported = 0
        duplicates = 0
        conflicts = 0
        rejected = []
        seen_references = set()

        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=";")
            required = {
                "Référence", "Date de l'accident", "Heure", "Type d'accident",
                "Gravité", "Statut", "Mode", "Latitude", "Longitude",
                "Zone de couverture", "Véhicules impliqués (approx.)", "Blessés",
                "Décès", "Description", "Photos (nombre)", "Signalé le",
                "Modifié le", "Traité le", "Donnée de démonstration",
            }
            missing = required - set(reader.fieldnames or [])
            if missing:
                raise CommandError("Colonnes historiques absentes : " + ", ".join(sorted(missing)))

            for row_number, row in enumerate(reader, start=2):
                detected += 1
                reference = (row["Référence"] or "").strip()
                if not reference:
                    rejected.append((row_number, "référence absente"))
                    continue
                if reference in seen_references:
                    duplicates += 1
                    continue
                seen_references.add(reference)

                try:
                    report = self._build_report(row, source.name)
                except (KeyError, ValueError) as exc:
                    rejected.append((row_number, str(exc)))
                    continue

                existing = AccidentReport.objects.filter(reference=reference).first()
                if existing:
                    differences = self._differences(existing, report)
                    if differences:
                        conflicts += 1
                        rejected.append((row_number, f"{reference} existe déjà avec des différences : {', '.join(differences)}"))
                    else:
                        duplicates += 1
                    continue

                with transaction.atomic():
                    report.save()
                    AccidentReport.objects.filter(pk=report.pk).update(
                        created_at=self._parse_datetime(row["Signalé le"]),
                        updated_at=self._parse_datetime(row["Modifié le"]),
                        verified_at=(
                            self._parse_datetime(row["Traité le"])
                            if row["Traité le"].strip()
                            else None
                        ),
                    )
                imported += 1

        self._synchronize_reference_sequence()

        self.stdout.write(self.style.SUCCESS(
            f"Import historique terminé : {imported} importé(s), {duplicates} doublon(s), "
            f"{conflicts} conflit(s), {len(rejected) - conflicts} rejet(s)."
        ))
        self.stdout.write(f"  Fichier analysé : {detected} ligne(s) détectée(s)")
        for row_number, reason in rejected:
            self.stdout.write(self.style.WARNING(f"  Ligne {row_number} : {reason}"))

    def _synchronize_reference_sequence(self):
        table = connection.ops.quote_name(AccidentReport._meta.db_table)
        sequence = connection.ops.quote_name(REFERENCE_SEQUENCE)
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT MAX(SUBSTRING(reference FROM '^ACC-[0-9]{{4}}-([0-9]+)$')::bigint)
                FROM {table}
                """
            )
            highest_reference = cursor.fetchone()[0]
            if highest_reference is not None:
                cursor.execute(
                    f"""
                    SELECT setval(%s::regclass, GREATEST(%s, last_value), true)
                    FROM {sequence}
                    """,
                    [REFERENCE_SEQUENCE, highest_reference],
                )

    def _parse_datetime(self, value):
        value = (value or "").strip()
        if not value:
            return None
        parsed = datetime.strptime(value, "%Y-%m-%d %H:%M")
        return timezone.make_aware(parsed, timezone.get_default_timezone())

    def _parse_optional_int(self, value):
        value = (value or "").strip()
        return int(value) if value else None

    def _build_report(self, row, source_name):
        accident_type = TYPE_MAP.get(row["Type d'accident"].strip())
        if accident_type is None:
            raise ValueError("type d'accident inconnu : " + row["Type d'accident"])

        severity = SEVERITY_MAP.get(row["Gravité"].strip())
        if severity is None:
            raise ValueError("gravité inconnue : " + row["Gravité"])

        status = STATUS_MAP.get(row["Statut"].strip())
        if status is None:
            raise ValueError("statut inconnu : " + row["Statut"])

        cause_label = (row.get("Cause de l'accident") or "").strip()
        cause = CAUSE_MAP.get(cause_label) if cause_label else None
        if cause_label and cause is None:
            raise ValueError(f"cause inconnue : {cause_label}")

        accident_date = datetime.strptime(row["Date de l'accident"].strip(), "%Y-%m-%d").date()
        accident_time = datetime.strptime(row["Heure"].strip(), "%H:%M").time()
        latitude = float(row["Latitude"].strip())
        longitude = float(row["Longitude"].strip())
        mode = row["Mode"].strip()
        if mode not in ("Anonyme", "Identifié"):
            raise ValueError(f"mode inconnu : {mode}")

        vehicle_count = self._parse_optional_int(row["Véhicules impliqués (approx.)"])
        injured_count = int(row["Blessés"].strip())
        death_count = int(row["Décès"].strip())
        photo_count = int(row["Photos (nombre)"].strip())
        is_demo_label = row["Donnée de démonstration"].strip()
        if is_demo_label not in ("Oui", "Non"):
            raise ValueError(f"indicateur de démonstration invalide : {is_demo_label}")

        return AccidentReport(
            reference=row["Référence"].strip(),
            is_anonymous=(mode == "Anonyme"),
            user=None,
            accident_type=accident_type,
            accident_cause=cause,
            accident_date=accident_date,
            accident_time=accident_time,
            severity=severity,
            vehicle_count=vehicle_count,
            injured_count=injured_count,
            death_count=death_count,
            description=(row["Description"] or "").strip(),
            location=Point(longitude, latitude, srid=4326),
            status=status,
            is_demo=(is_demo_label == "Oui"),
            coverage_zone_label=row["Zone de couverture"].strip(),
            historical_photo_count=photo_count,
            historical_source_file=source_name,
            created_at=self._parse_datetime(row["Signalé le"]),
            updated_at=self._parse_datetime(row["Modifié le"]),
            verified_at=(
                self._parse_datetime(row["Traité le"])
                if row["Traité le"].strip()
                else None
            ),
        )

    def _differences(self, existing, incoming):
        fields = [
            "reference", "is_anonymous", "accident_type", "accident_cause",
            "accident_date", "accident_time", "severity", "vehicle_count",
            "injured_count", "death_count", "description", "status", "is_demo",
            "coverage_zone_label", "historical_photo_count",
            "created_at", "updated_at", "verified_at",
        ]
        differences = []
        for field in fields:
            if getattr(existing, field) != getattr(incoming, field):
                differences.append(field)
        if round(existing.longitude, 6) != round(incoming.location.x, 6):
            differences.append("longitude")
        if round(existing.latitude, 6) != round(incoming.location.y, 6):
            differences.append("latitude")
        return differences
