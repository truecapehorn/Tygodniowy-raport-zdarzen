import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from app import create_app, get_db, save_factory_settings
from stats import compute_stats

NOW = datetime(2026, 11, 14, 12, 0)


def form(**overrides):
    data = {
        "occurrence_at": "2026-10-20T11:13",
        "repaired_at": "2026-10-26T08:00",
        "machine_name": "REMS",
        "machine_type": "Magnum 380011",
        "serial_number": "060005-2012",
        "event_type": "Awaria",
        "description": "Pompka nie podaje chłodziwa",
    }
    data.update(overrides)
    return data


class DowntimeOverrideTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.temp_dir.name) / "test.sqlite3"),
            "UPLOAD_DIR": str(Path(self.temp_dir.name) / "uploads"),
            "SECRET_KEY": "test",
        })
        self.client = self.app.test_client()
        # Fabryka i maszyna pracują całą dobę przez 7 dni, więc czas wykluczenia = różnica dat,
        # jak w prostych przykładach testów.
        with self.app.app_context():
            save_factory_settings({"work_days": "mon_sun", "shifts_weekdays": 3, "shifts_saturday": 3, "shifts_sunday": 3})
            db = get_db()
            db.execute(
                "INSERT INTO machines(name, machine_type, serial_number, shifts_per_day) VALUES (?, ?, ?, 3)",
                ("REMS", "Magnum 380011", "060005-2012"),
            )
            db.commit()

    def tearDown(self):
        self.temp_dir.cleanup()

    def create(self, **overrides):
        response = self.client.post("/", data=form(**overrides), follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            return get_db().execute("SELECT MAX(id) FROM repair_records").fetchone()[0]

    def api(self, record_id):
        return self.client.get(f"/api/record/{record_id}").get_json()

    def test_without_manual_value_exclusion_follows_dates(self):
        record = self.api(self.create())
        self.assertEqual(record["downtime_hours"], 140.78)
        self.assertIsNone(record["downtime_override"])

    def test_duration_under_one_hour_keeps_fractional_hours(self):
        record = self.api(self.create(
            occurrence_at="2026-10-20T10:30", repaired_at="2026-10-20T11:00",
        ))
        self.assertEqual(record["downtime_hours"], 0.5)

    def test_repair_date_before_occurrence_is_rejected(self):
        record_id = self.create()
        response = self.client.patch(f"/api/record/{record_id}", json=form(
            occurrence_at="2026-11-12T10:30", repaired_at="2026-11-10T10:50",
        ))
        self.assertEqual(response.status_code, 400)
        self.assertIn("Data naprawienia nie może być wcześniejsza", response.get_json()["error"])

    def test_manual_value_adjusts_downtime(self):
        record = self.api(self.create(downtime_hours="1"))
        self.assertEqual(record["downtime_hours"], 1.0)
        self.assertEqual(record["downtime_override"], 1.0)

    def test_equal_value_stays_automatic_and_tracks_date_changes(self):
        record_id = self.create(downtime_hours="140,78")
        self.assertIsNone(self.api(record_id)["downtime_override"])
        self.client.patch(f"/api/record/{record_id}", json=form(
            repaired_at="2026-10-21T11:13", downtime_hours="",
        ))
        self.assertEqual(self.api(record_id)["downtime_hours"], 24.0)

    def test_edit_sets_and_clears_manual_value(self):
        record_id = self.create()
        self.assertEqual(self.client.patch(
            f"/api/record/{record_id}", json=form(downtime_hours="1.5"),
        ).status_code, 200)
        self.assertEqual(self.api(record_id)["downtime_hours"], 1.5)
        self.client.patch(f"/api/record/{record_id}", json=form(downtime_hours=""))
        record = self.api(record_id)
        self.assertIsNone(record["downtime_override"])
        self.assertEqual(record["downtime_hours"], 140.78)

    def test_invalid_values_are_rejected(self):
        record_id = self.create()
        for bad in ("-1", "abc"):
            response = self.client.patch(f"/api/record/{record_id}", json=form(downtime_hours=bad))
            self.assertEqual(response.status_code, 400, bad)
            self.assertIn("Wykluczenie z produkcji", response.get_json()["error"])
        page = self.client.post("/new", data=form(downtime_hours="-2")).get_data(as_text=True)
        self.assertIn("Wykluczenie z produkcji nie może być ujemne.", page)

    def test_export_import_and_duplicate_detection_keep_manual_value(self):
        manual_id = self.create(downtime_hours="1")
        self.create(occurrence_at="2026-10-01T08:00", repaired_at="2026-10-01T10:00")
        exported = self.client.get("/export").data
        sheet = load_workbook(io.BytesIO(exported)).active
        header = [cell.value for cell in sheet[1]]
        column = header.index("Wykluczenie z prod.[h]")
        self.assertEqual(sorted(row[column] for row in sheet.iter_rows(min_row=2, values_only=True)), [1.0, 2.0])
        again = self.client.post(
            "/import", data={"file": (io.BytesIO(exported), "eksport.xlsx")},
            content_type="multipart/form-data", follow_redirects=True,
        )
        self.assertIn("Zaimportowano 0 rekordów, pominięto 2.", again.get_data(as_text=True))
        with self.app.app_context():
            db = get_db()
            db.execute("DELETE FROM repair_records")
            db.commit()
        self.client.post(
            "/import", data={"file": (io.BytesIO(exported), "eksport.xlsx")},
            content_type="multipart/form-data", follow_redirects=True,
        )
        with self.app.app_context():
            rows = get_db().execute(
                "SELECT downtime_hours, downtime_override FROM repair_records ORDER BY occurrence_at"
            ).fetchall()
        self.assertEqual([(r["downtime_hours"], r["downtime_override"]) for r in rows], [(2.0, None), (1.0, 1.0)])
        self.assertIsNotNone(manual_id)

    def test_pdf_and_forms_expose_exclusion_field(self):
        record_id = self.create(downtime_hours="1")
        self.assertEqual(self.client.get(f"/record/{record_id}/pdf").status_code, 200)
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn("Wykluczenie z prod.[h]", page)
        self.assertIn("js/downtime_hours.js", page)
        self.assertIn('name="downtime_hours"', self.client.get("/new").get_data(as_text=True))
        self.assertNotIn("Czas aktywnej naprawy", page)


class DowntimeStatsTests(unittest.TestCase):
    @staticmethod
    def failure(record_id, downtime):
        return {
            "id": record_id, "machine_id": 1, "machine_name": "REMS", "machine_type": "Magnum",
            "serial_number": "1", "event_type": "Awaria",
            "occurrence_at": datetime(2026, 11, record_id, 8), "repaired_at": datetime(2026, 11, record_id, 9),
            "downtime_hours": downtime, "material_cost": 0, "spare_parts_cost": 0,
            "service_cost": 0, "total_cost": 0,
        }

    def test_mttr_uses_exclusion_duration(self):
        payload = compute_stats([self.failure(1, 1.0), self.failure(2, 3.0)], [], preset="all", now=NOW)
        kpis = {item["key"]: item for item in payload["kpis"]}
        self.assertEqual(kpis["downtime_h"]["value"], 4.0)
        self.assertEqual(kpis["mttr_h"]["value"], 2.0)
        machine = payload["machines"][0]
        self.assertEqual(machine["downtime_h"], 4.0)
        self.assertEqual(machine["mttr_h"], 2.0)


if __name__ == "__main__":
    unittest.main()
