import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from app import create_app, get_db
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


class RepairHoursTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.temp_dir.name) / "test.sqlite3"),
            "UPLOAD_DIR": str(Path(self.temp_dir.name) / "uploads"),
            "SECRET_KEY": "test",
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def create(self, **overrides):
        response = self.client.post("/", data=form(**overrides), follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            return get_db().execute("SELECT MAX(id) FROM repair_records").fetchone()[0]

    def api(self, record_id):
        return self.client.get(f"/api/record/{record_id}").get_json()

    def test_without_manual_value_repair_time_follows_dates(self):
        record = self.api(self.create())

        self.assertEqual(record["downtime_hours"], 140.78)
        self.assertIsNone(record["repair_hours"])
        self.assertEqual(record["repair_hours_effective"], 140.78)

    def test_manual_value_is_stored_and_downtime_is_unchanged(self):
        record = self.api(self.create(repair_hours="1"))

        self.assertEqual(record["downtime_hours"], 140.78)
        self.assertEqual(record["repair_hours"], 1.0)
        self.assertEqual(record["repair_hours_effective"], 1.0)

    def test_value_equal_to_calculated_difference_stays_automatic(self):
        record_id = self.create(repair_hours="140,78")
        self.assertIsNone(self.api(record_id)["repair_hours"])

        # po zmianie dat automatyczny czas dalej podąża za różnicą
        self.client.patch(f"/api/record/{record_id}", json=form(
            repaired_at="2026-10-21T11:13", repair_hours="",
        ))
        record = self.api(record_id)
        self.assertEqual(record["downtime_hours"], 24.0)
        self.assertEqual(record["repair_hours_effective"], 24.0)

    def test_edit_sets_and_clears_manual_value(self):
        record_id = self.create()

        self.assertEqual(self.client.patch(
            f"/api/record/{record_id}", json=form(repair_hours="1.5"),
        ).status_code, 200)
        self.assertEqual(self.api(record_id)["repair_hours_effective"], 1.5)

        self.client.patch(f"/api/record/{record_id}", json=form(repair_hours=""))
        record = self.api(record_id)
        self.assertIsNone(record["repair_hours"])
        self.assertEqual(record["repair_hours_effective"], 140.78)

    def test_invalid_values_are_rejected(self):
        record_id = self.create()
        for bad in ("-1", "abc"):
            response = self.client.patch(f"/api/record/{record_id}", json=form(repair_hours=bad))
            self.assertEqual(response.status_code, 400, bad)
            self.assertIn("Czas aktywnej naprawy", response.get_json()["error"])

        page = self.client.post("/new", data=form(repair_hours="-2")).get_data(as_text=True)
        self.assertIn("Czas aktywnej naprawy nie może być ujemny.", page)

    def test_export_and_import_keep_manual_value(self):
        manual_id = self.create(repair_hours="1")
        self.create(occurrence_at="2026-10-01T08:00", repaired_at="2026-10-01T10:00")

        exported = self.client.get("/export").data
        sheet = load_workbook(io.BytesIO(exported)).active
        header = [cell.value for cell in sheet[1]]
        column = header.index("Czas aktywnej naprawy [h]")
        self.assertEqual(sorted(row[column] for row in sheet.iter_rows(min_row=2, values_only=True)), [1.0, 2.0])

        # ponowny import tych samych danych nie tworzy duplikatów
        again = self.client.post(
            "/import",
            data={"file": (io.BytesIO(exported), "eksport.xlsx")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn("Zaimportowano 0 rekordów, pominięto 2.", again.get_data(as_text=True))

        # import do czystej bazy odtwarza ręczny czas
        with self.app.app_context():
            db = get_db()
            db.execute("DELETE FROM repair_records")
            db.commit()
        self.client.post(
            "/import",
            data={"file": (io.BytesIO(exported), "eksport.xlsx")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        with self.app.app_context():
            rows = get_db().execute(
                "SELECT downtime_hours, repair_hours FROM repair_records ORDER BY occurrence_at"
            ).fetchall()
        self.assertEqual([(r["downtime_hours"], r["repair_hours"]) for r in rows], [(2.0, None), (140.78, 1.0)])
        self.assertIsNotNone(manual_id)

    def test_pdf_and_forms_expose_the_field(self):
        record_id = self.create(repair_hours="1")
        pdf = self.client.get(f"/record/{record_id}/pdf")
        self.assertEqual(pdf.status_code, 200)

        page = self.client.get("/").get_data(as_text=True)
        self.assertIn("Czas aktywnej naprawy [h]", page)
        self.assertIn("js/repair_hours.js", page)
        self.assertIn('name="repair_hours"', self.client.get("/new").get_data(as_text=True))


class RepairHoursStatsTests(unittest.TestCase):
    @staticmethod
    def failure(record_id, downtime, repair=None):
        item = {
            "id": record_id, "machine_id": 1, "machine_name": "REMS", "machine_type": "Magnum",
            "serial_number": "1", "event_type": "Awaria",
            "occurrence_at": datetime(2026, 11, record_id, 8), "repaired_at": datetime(2026, 11, record_id, 9),
            "downtime_hours": downtime, "material_cost": 0, "spare_parts_cost": 0,
            "service_cost": 0, "total_cost": 0,
        }
        if repair is not None:
            item["repair_hours"] = repair
        return item

    def test_mttr_uses_active_repair_time_but_downtime_keeps_total(self):
        records = [self.failure(1, 140.0, repair=1.0), self.failure(2, 3.0)]
        payload = compute_stats(records, [], preset="all", now=NOW)
        kpis = {item["key"]: item for item in payload["kpis"]}

        self.assertEqual(kpis["downtime_h"]["value"], 143.0)
        self.assertEqual(kpis["mttr_h"]["value"], 2.0)  # (1.0 + 3.0 z braku wpisu) / 2
        machine = payload["machines"][0]
        self.assertEqual(machine["downtime_h"], 143.0)
        self.assertEqual(machine["mttr_h"], 2.0)


if __name__ == "__main__":
    unittest.main()
