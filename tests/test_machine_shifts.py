import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import create_app, get_db
from test_machine_stats_flag import OLD_MACHINES_TABLE


class MachineShiftsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "test.sqlite3")
        self.app = self.make_app()
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["logged_in"] = True
            session["role"] = "admin"
            session["username"] = "admin"

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_app(self):
        return create_app(
            {
                "TESTING": True,
                "DATABASE": self.db_path,
                "UPLOAD_DIR": str(Path(self.temp_dir.name) / "uploads"),
                "SECRET_KEY": "test",
            }
        )

    def create_machine(self, name, serial, **extra):
        self.client.post(
            "/admin/machines/new",
            data={"name": name, "machine_type": "Typ", "serial_number": serial, **extra},
            follow_redirects=True,
        )
        return self.machine_row(name)

    def machine_row(self, name):
        with self.app.app_context():
            row = get_db().execute("SELECT * FROM machines WHERE name = ?", (name,)).fetchone()
            return dict(row) if row else None

    def edit_machine(self, machine, **extra):
        data = {"name": machine["name"], "machine_type": machine["machine_type"], "serial_number": machine["serial_number"]}
        data.update(extra)
        return self.client.post(f"/admin/machines/{machine['id']}/edit", data=data, follow_redirects=True)

    def add_failure(self, machine_name, serial, occurred, repaired):
        self.client.post(
            "/",
            data={
                "occurrence_at": occurred,
                "repaired_at": repaired,
                "machine_name": machine_name,
                "machine_type": "Typ",
                "serial_number": serial,
                "event_type": "Awaria",
                "description": "Test",
                "labor_cost": "1",
                "material_cost": "0",
                "spare_parts_cost": "0",
                "service_cost": "0",
            },
        )

    def test_migration_gives_existing_machines_one_shift(self):
        old_db_path = str(Path(self.temp_dir.name) / "old.sqlite3")
        connection = sqlite3.connect(old_db_path)
        connection.execute(OLD_MACHINES_TABLE)
        connection.execute("INSERT INTO machines(name, machine_type, serial_number) VALUES ('Stara', 'Typ', 'S-1')")
        connection.commit()
        connection.close()
        self.db_path = old_db_path

        app = self.make_app()

        with app.app_context():
            value = get_db().execute("SELECT shifts_per_day FROM machines WHERE name = 'Stara'").fetchone()[0]
        self.assertEqual(value, 1)

    def test_new_machine_has_one_shift_by_default(self):
        self.assertEqual(self.create_machine("Prasa", "P-1")["shifts_per_day"], 1)

    def test_machine_can_be_created_with_chosen_shifts(self):
        self.assertEqual(self.create_machine("Prasa", "P-1", shifts_per_day="2")["shifts_per_day"], 2)

    def test_edit_changes_shifts_and_missing_field_keeps_value(self):
        machine = self.create_machine("Prasa", "P-1")

        self.edit_machine(machine, shifts_per_day="3")
        self.assertEqual(self.machine_row("Prasa")["shifts_per_day"], 3)

        self.edit_machine(self.machine_row("Prasa"), notes="Bez pola zmian")
        self.assertEqual(self.machine_row("Prasa")["shifts_per_day"], 3)

    def test_invalid_shifts_are_rejected(self):
        self.assertIsNone(self.create_machine("Zła", "Z-1", shifts_per_day="5"))
        machine = self.create_machine("Prasa", "P-1")
        self.edit_machine(machine, shifts_per_day="0")
        self.assertEqual(self.machine_row("Prasa")["shifts_per_day"], 1)

    def test_stats_mtbf_uses_machine_shifts(self):
        machine = self.create_machine("Prasa", "P-1", shifts_per_day="2")
        self.add_failure("Prasa", "P-1", "2026-08-30T08:00", "2026-08-30T10:00")
        self.add_failure("Prasa", "P-1", "2026-09-01T10:00", "2026-09-01T11:00")  # 48 h po naprawie

        payload = self.client.get("/api/stats?preset=all").get_json()

        row = next(item for item in payload["machines"] if item["machine_id"] == machine["id"])
        self.assertEqual(row["shifts_per_day"], 2)
        self.assertEqual(row["mtbf_h"], 32.0)  # 48 h kalendarzowych * 16/24

    def test_machines_page_shows_shifts_field(self):
        html = self.client.get("/admin/machines").get_data(as_text=True)
        self.assertIn('name="shifts_per_day"', html)


if __name__ == "__main__":
    unittest.main()
