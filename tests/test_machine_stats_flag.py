import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import create_app, get_db, save_scheduled_event

OLD_MACHINES_TABLE = """
CREATE TABLE machines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    machine_type TEXT NOT NULL,
    serial_number TEXT NOT NULL,
    machine_category TEXT,
    commissioning_date TEXT,
    warranty_period_months INTEGER,
    warranty_end_date TEXT,
    power REAL,
    power_unit TEXT,
    protection_a TEXT,
    seller_data TEXT,
    notes TEXT,
    UNIQUE(name, machine_type, serial_number)
)
"""


class MachineStatsFlagTests(unittest.TestCase):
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

    # ---- helpers ----------------------------------------------------------------

    def create_machine(self, name, serial, **extra):
        response = self.client.post(
            "/admin/machines/new",
            data={"name": name, "machine_type": "Typ", "serial_number": serial, **extra},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        return self.machine_row(name)

    def machine_row(self, name):
        with self.app.app_context():
            return dict(get_db().execute("SELECT * FROM machines WHERE name = ?", (name,)).fetchone())

    def edit_machine(self, machine, **extra):
        data = {"name": machine["name"], "machine_type": machine["machine_type"], "serial_number": machine["serial_number"]}
        data.update(extra)
        return self.client.post(f"/admin/machines/{machine['id']}/edit", data=data, follow_redirects=True)

    def add_record(self, machine_name, serial, occurred="2026-08-30T08:00", repaired="2026-08-30T10:00"):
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

    # ---- schema / migration --------------------------------------------------------

    def test_migration_adds_column_with_default_to_existing_database(self):
        old_db_path = str(Path(self.temp_dir.name) / "old.sqlite3")
        connection = sqlite3.connect(old_db_path)
        connection.execute(OLD_MACHINES_TABLE)
        connection.execute("INSERT INTO machines(name, machine_type, serial_number) VALUES ('Stara', 'Typ', 'S-1')")
        connection.commit()
        connection.close()
        self.db_path = old_db_path

        app = self.make_app()

        with app.app_context():
            columns = {row["name"] for row in get_db().execute("PRAGMA table_info(machines)").fetchall()}
            value = get_db().execute("SELECT include_in_stats FROM machines WHERE name = 'Stara'").fetchone()[0]
        self.assertIn("include_in_stats", columns)
        self.assertEqual(value, 1)

    # ---- machine panel -----------------------------------------------------------------

    def test_new_machine_is_included_by_default(self):
        self.assertEqual(self.create_machine("Prasa", "P-1")["include_in_stats"], 1)

    def test_machine_can_be_created_excluded(self):
        self.assertEqual(self.create_machine("Budynek", "B-1", include_in_stats="0")["include_in_stats"], 0)

    def test_edit_changes_flag_and_missing_field_keeps_current_value(self):
        machine = self.create_machine("Budynek", "B-1")

        self.edit_machine(machine, include_in_stats="0")
        self.assertEqual(self.machine_row("Budynek")["include_in_stats"], 0)

        self.edit_machine(self.machine_row("Budynek"), notes="Bez pola flagi")
        self.assertEqual(self.machine_row("Budynek")["include_in_stats"], 0)

        self.edit_machine(self.machine_row("Budynek"), include_in_stats="1")
        self.assertEqual(self.machine_row("Budynek")["include_in_stats"], 1)

    def test_invalid_flag_value_is_rejected(self):
        machine = self.create_machine("Prasa", "P-1")

        response = self.edit_machine(machine, include_in_stats="2")

        self.assertIn("Uwzględniaj w statystykach", response.get_data(as_text=True))
        self.assertEqual(self.machine_row("Prasa")["include_in_stats"], 1)

    def test_machine_list_shows_column_badge_and_form_field(self):
        self.create_machine("Budynek", "B-1", include_in_stats="0")
        self.create_machine("Prasa", "P-1")

        page = self.client.get("/admin/machines").get_data(as_text=True)

        self.assertIn("KPI <span aria-hidden", page)
        self.assertIn('<span class="machine-stats-badge is-off">Nie</span>', page)
        self.assertIn('<span class="machine-stats-badge is-on">Tak</span>', page)
        self.assertIn('data-include-in-stats="0"', page)
        self.assertIn('name="include_in_stats"', page)

    def test_machine_list_hides_kpi_column_for_non_admins(self):
        self.create_machine("Prasa", "P-1")
        with self.app.app_context():
            user_id = get_db().execute(
                "INSERT INTO users(username, password_hash, can_create_records, created_at, updated_at) "
                "VALUES ('operator', 'x', 1, '2026-01-01', '2026-01-01')"
            ).lastrowid
            get_db().commit()
        with self.client.session_transaction() as session:
            session["role"] = "user"
            session["username"] = "operator"
            session["user_id"] = user_id

        page = self.client.get("/admin/machines").get_data(as_text=True)

        self.assertNotIn("KPI <span aria-hidden", page)
        self.assertNotIn("machine-stats-badge", page)

    # ---- statistics --------------------------------------------------------------------

    def test_excluded_machine_is_left_out_of_statistics(self):
        self.create_machine("Prasa", "P-1")
        budynek = self.create_machine("Budynek", "B-1")
        self.add_record("Prasa", "P-1")
        self.add_record("Budynek", "B-1", occurred="2026-09-01T08:00", repaired="2026-09-01T20:00")
        with self.app.test_request_context():
            for machine_name, serial in (("Prasa", "P-1"), ("Budynek", "B-1")):
                save_scheduled_event({
                    "machine_name": machine_name, "machine_type": "Typ", "serial_number": serial,
                    "event_type": "Przegląd", "description": "Przegląd", "planned_at": "2025-01-10T08:00",
                })

        before = self.client.get("/api/stats?preset=all").get_json()
        self.assertEqual(before["meta"]["record_count"], 2)
        self.assertEqual(before["overdue"]["total"], 2)

        self.edit_machine(budynek, include_in_stats="0")

        after = self.client.get("/api/stats?preset=all").get_json()
        self.assertEqual(after["meta"]["record_count"], 1)
        self.assertEqual([row["name"] for row in after["machines"]], ["Prasa"])
        self.assertEqual(after["overdue"]["total"], 1)
        failures = next(item for item in after["kpis"] if item["key"] == "failures")
        self.assertEqual(failures["value"], 1)

    def test_stats_page_lists_excluded_machines_and_hides_them_from_filter(self):
        prasa = self.create_machine("Prasa", "P-1")
        budynek = self.create_machine("Budynek", "B-1", include_in_stats="0")

        page = self.client.get("/admin/statystyki?preset=all").get_data(as_text=True)

        self.assertIn("Pominięte w statystykach (1)", page)
        self.assertIn("Budynek", page)
        self.assertIn("Zmień w panelu maszyn", page)
        self.assertIn(f'<option value="{prasa["id"]}"', page)
        self.assertNotIn(f'<option value="{budynek["id"]}"', page)

    def test_stats_page_without_excluded_machines_has_no_note(self):
        self.create_machine("Prasa", "P-1")

        page = self.client.get("/admin/statystyki?preset=all").get_data(as_text=True)

        self.assertNotIn("Pominięte w statystykach", page)

    def test_machine_id_of_excluded_machine_is_ignored(self):
        self.create_machine("Prasa", "P-1")
        budynek = self.create_machine("Budynek", "B-1", include_in_stats="0")
        self.add_record("Prasa", "P-1")

        payload = self.client.get(f"/api/stats?preset=all&machine_id={budynek['id']}").get_json()

        self.assertIsNone(payload["meta"]["machine_id"])
        self.assertEqual(payload["meta"]["record_count"], 1)


if __name__ == "__main__":
    unittest.main()
