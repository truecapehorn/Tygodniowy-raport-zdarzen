import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import SCHEMA, create_app, get_db, save_factory_settings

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

    def set_factory(self, work_days="mon_sun", weekdays=3, saturday=3, sunday=3):
        with self.app.app_context():
            save_factory_settings({
                "work_days": work_days, "shifts_weekdays": weekdays,
                "shifts_saturday": saturday, "shifts_sunday": sunday,
            })
            get_db().commit()

    def test_stats_mtbf_uses_machine_shifts(self):
        self.set_factory()  # daty testu wypadają w weekend
        machine = self.create_machine("Prasa", "P-1", shifts_per_day="2")
        self.add_failure("Prasa", "P-1", "2026-08-30T08:00", "2026-08-30T10:00")
        self.add_failure("Prasa", "P-1", "2026-09-01T10:00", "2026-09-01T11:00")  # 48 h po naprawie

        payload = self.client.get("/api/stats?preset=all").get_json()

        row = next(item for item in payload["machines"] if item["machine_id"] == machine["id"])
        self.assertEqual(row["shifts_per_day"], 2)
        self.assertEqual(row["mtbf_h"], 32.0)  # 48 h kalendarzowych * 16/24

    def test_machines_page_shows_shifts_and_start_fields(self):
        html = self.client.get("/admin/machines").get_data(as_text=True)
        self.assertIn('name="shifts_per_day"', html)
        self.assertIn('name="work_start_hour"', html)

    def test_new_machine_starts_at_seven_by_default_and_start_is_validated(self):
        self.assertEqual(self.create_machine("Prasa", "P-1")["work_start_hour"], 7)
        self.assertEqual(self.create_machine("Szlifierka", "S-1", work_start_hour="22")["work_start_hour"], 22)
        self.assertIsNone(self.create_machine("Zła", "Z-1", work_start_hour="24"))

    # ---- Wykluczenie z prod. w oknie pracy maszyny ------------------------------------

    def record_form(self, **overrides):
        data = {
            "occurrence_at": "2026-10-19T13:00",
            "repaired_at": "2026-10-20T11:36",
            "machine_name": "SafanDarley",
            "machine_type": "E-Brake",
            "serial_number": "M6244",
            "event_type": "Awaria",
            "description": "Maszyna nie reaguje na stopkę",
        }
        data.update(overrides)
        return data

    def create_record(self, **overrides):
        self.client.post("/", data=self.record_form(**overrides), follow_redirects=True)
        with self.app.app_context():
            return get_db().execute("SELECT MAX(id) FROM repair_records").fetchone()[0]

    def api(self, record_id):
        return self.client.get(f"/api/record/{record_id}").get_json()

    def stored(self, record_id):
        with self.app.app_context():
            row = get_db().execute(
                "SELECT downtime_hours, downtime_override FROM repair_records WHERE id = ?", (record_id,)
            ).fetchone()
            return row["downtime_hours"], row["downtime_override"]

    def test_default_machine_excludes_only_hours_inside_one_shift(self):
        record_id = self.create_record()  # nowa maszyna: 1 zmiana od 7:00, czyli 2 h + 4,6 h
        self.assertEqual(self.api(record_id)["downtime_hours"], 6.6)
        self.assertEqual(self.stored(record_id), (6.6, None))

    def test_machine_with_three_shifts_keeps_calendar_difference(self):
        self.create_machine("SafanDarley", "M6244", shifts_per_day="3")
        with self.app.app_context():
            get_db().execute("UPDATE machines SET machine_type = 'E-Brake' WHERE name = 'SafanDarley'")
            get_db().commit()
        self.assertEqual(self.api(self.create_record())["downtime_hours"], 22.6)

    def test_manual_value_is_kept_and_wins(self):
        record_id = self.create_record(downtime_hours="3")
        self.assertEqual(self.api(record_id)["downtime_hours"], 3.0)
        self.assertEqual(self.stored(record_id), (3.0, 3.0))

    def test_changing_machine_window_recalculates_automatic_values_only(self):
        auto_id = self.create_record()
        manual_id = self.create_record(occurrence_at="2026-10-21T08:00", repaired_at="2026-10-21T10:00",
                                       downtime_hours="1.5")
        with self.app.app_context():
            machine = dict(get_db().execute("SELECT * FROM machines WHERE name = 'SafanDarley'").fetchone())

        self.edit_machine(machine, shifts_per_day="3")
        self.assertEqual(self.stored(auto_id), (22.6, None))
        self.assertEqual(self.stored(manual_id), (1.5, 1.5))

        self.edit_machine(machine, shifts_per_day="1", work_start_hour="6")  # okno 6-14
        self.assertEqual(self.stored(auto_id), (6.6, None))

        self.edit_machine(machine, shifts_per_day="1", work_start_hour="22")  # okno 22-6
        self.assertEqual(self.stored(auto_id), (8.0, None))
        self.assertEqual(self.stored(manual_id), (1.5, 1.5))

    def test_downtime_hours_api_uses_machine_window(self):
        self.create_machine("Prasa", "P-1", shifts_per_day="2", work_start_hour="6")  # 6-22
        params = {
            "occurrence_at": "2026-10-19T13:00", "repaired_at": "2026-10-20T11:36",
            "machine_name": "Prasa", "machine_type": "Typ", "serial_number": "P-1",
        }
        self.assertEqual(self.client.get("/api/downtime-hours", query_string=params).get_json()["hours"], 14.6)
        params.update(machine_name="Nieznana")  # nowa maszyna dostanie domyślne okno 7-15
        self.assertEqual(self.client.get("/api/downtime-hours", query_string=params).get_json()["hours"], 6.6)
        params.update(repaired_at="2026-10-19T12:00")
        self.assertIsNone(self.client.get("/api/downtime-hours", query_string=params).get_json()["hours"])

    # ---- harmonogram fabryki (dni i zmiany) -----------------------------------------------

    FRIDAY_14 = "2026-10-23T14:00"
    MONDAY_10 = "2026-10-26T10:00"

    def post_factory(self, **data):
        return self.client.post("/admin/settings/factory", data=data, follow_redirects=True)

    def test_default_factory_works_monday_to_friday_only(self):
        record_id = self.create_record(occurrence_at=self.FRIDAY_14, repaired_at=self.MONDAY_10)
        self.assertEqual(self.api(record_id)["downtime_hours"], 4.0)  # 1 h w piątek + 3 h w poniedziałek

    def test_saturday_and_sunday_count_when_factory_works_them(self):
        record_id = self.create_record(occurrence_at=self.FRIDAY_14, repaired_at=self.MONDAY_10)

        self.post_factory(work_days="mon_sat", shifts_weekdays="3", shifts_saturday="1", shifts_sunday="1")
        self.assertEqual(self.api(record_id)["downtime_hours"], 12.0)  # + sobota 7-15

        self.post_factory(work_days="mon_sun", shifts_weekdays="3", shifts_saturday="1", shifts_sunday="1")
        self.assertEqual(self.api(record_id)["downtime_hours"], 20.0)  # + niedziela 7-15

        self.post_factory(work_days="mon_fri", shifts_weekdays="3")  # pola weekendu nie są wysyłane
        self.assertEqual(self.api(record_id)["downtime_hours"], 4.0)
        self.assertEqual(self.stored(record_id), (4.0, None))

    def test_factory_shift_limit_caps_machine_shifts(self):
        self.create_machine("Prasa", "P-1", shifts_per_day="3")
        self.post_factory(work_days="mon_fri", shifts_weekdays="1")
        params = {
            "occurrence_at": "2026-10-19T00:00", "repaired_at": "2026-10-20T00:00",
            "machine_name": "Prasa", "machine_type": "Typ", "serial_number": "P-1",
        }
        # maszyna ma 3 zmiany od 7:00, ale fabryka w pn-pt pracuje 1 zmianę: 7-15 w poniedziałek
        self.assertEqual(self.client.get("/api/downtime-hours", query_string=params).get_json()["hours"], 8.0)

    def test_factory_change_keeps_manual_values(self):
        manual_id = self.create_record(occurrence_at=self.FRIDAY_14, repaired_at=self.MONDAY_10, downtime_hours="9")
        self.post_factory(work_days="mon_sun", shifts_weekdays="3", shifts_saturday="1", shifts_sunday="1")
        self.assertEqual(self.stored(manual_id), (9.0, 9.0))

    def test_factory_settings_are_validated_and_shown_on_settings_page(self):
        self.post_factory(work_days="mon_sat", shifts_weekdays="2", shifts_saturday="1", shifts_sunday="1")
        html = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn('id="factory-schedule"', html)
        self.assertIn('name="work_days"', html)
        self.assertRegex(html, r'<option value="mon_sat" selected>')
        self.assertRegex(html, r'<option value="2" selected>')

        self.post_factory(work_days="codziennie", shifts_weekdays="1")  # nieznany tryb
        self.post_factory(work_days="mon_fri", shifts_weekdays="7")  # zła liczba zmian
        html = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertRegex(html, r'<option value="mon_sat" selected>')

    def test_non_admin_cannot_change_factory_schedule(self):
        with self.client.session_transaction() as session:
            session["role"] = "guest"
        self.post_factory(work_days="mon_sun", shifts_weekdays="3")
        with self.client.session_transaction() as session:
            session["role"] = "admin"
        self.assertNotIn('<option value="mon_sun" selected>', self.client.get("/admin/settings").get_data(as_text=True))

    def test_stats_mtbf_skips_weekend_when_factory_is_off(self):
        machine = self.create_machine("Prasa", "P-1")  # 1 zmiana od 7:00
        self.add_failure("Prasa", "P-1", "2026-10-23T13:00", "2026-10-23T14:00")  # piątek
        self.add_failure("Prasa", "P-1", "2026-10-26T10:00", "2026-10-26T11:00")  # poniedziałek

        payload = self.client.get("/api/stats?preset=all").get_json()

        row = next(item for item in payload["machines"] if item["machine_id"] == machine["id"])
        self.assertEqual(row["mtbf_h"], 4.0)  # pt 14-15 (1 h) + pn 7-10 (3 h)

    def test_migration_adds_settings_table_and_recalculates_weekends(self):
        old_db_path = str(Path(self.temp_dir.name) / "old3.sqlite3")
        connection = sqlite3.connect(old_db_path)
        connection.executescript(SCHEMA)
        connection.execute("DROP TABLE app_settings")
        connection.execute("INSERT INTO machines(name, machine_type, serial_number) VALUES ('Stara', 'Typ', 'S-1')")
        connection.execute(
            "INSERT INTO repair_records(record_year, record_week, week_sequence, machine_id, event_type,"
            " description, occurrence_at, repaired_at, downtime_hours, created_at)"
            " VALUES (2026, 43, 1, 1, 'Awaria', 'Test', '2026-10-23 14:00', '2026-10-26 10:00', 20.0, 'x')"
        )
        connection.commit()
        connection.close()
        self.db_path = old_db_path

        app = self.make_app()

        with app.app_context():
            hours = get_db().execute("SELECT downtime_hours FROM repair_records").fetchone()[0]
        self.assertEqual(hours, 4.0)

    def test_migration_recalculates_automatic_downtime_for_existing_records(self):
        old_db_path = str(Path(self.temp_dir.name) / "old2.sqlite3")
        old_schema = SCHEMA.replace("    work_start_hour INTEGER NOT NULL DEFAULT 7,\n", "")
        self.assertNotIn("work_start_hour", old_schema)
        connection = sqlite3.connect(old_db_path)
        connection.executescript(old_schema)
        connection.execute("INSERT INTO machines(name, machine_type, serial_number) VALUES ('Stara', 'Typ', 'S-1')")
        for override in (None, 5.0):
            connection.execute(
                "INSERT INTO repair_records(record_year, record_week, week_sequence, machine_id, event_type,"
                " description, occurrence_at, repaired_at, downtime_hours, downtime_override, created_at)"
                " VALUES (2026, 43, 1, 1, 'Awaria', 'Test', '2026-10-19 13:00', '2026-10-20 11:36', ?, ?, 'x')",
                (22.6 if override is None else override, override),
            )
        connection.commit()
        connection.close()
        self.db_path = old_db_path

        app = self.make_app()

        with app.app_context():
            rows = get_db().execute("SELECT downtime_hours, downtime_override FROM repair_records ORDER BY id").fetchall()
            start_hour = get_db().execute("SELECT work_start_hour FROM machines").fetchone()[0]
        self.assertEqual(start_hour, 7)
        self.assertEqual([(row[0], row[1]) for row in rows], [(6.6, None), (5.0, 5.0)])


if __name__ == "__main__":
    unittest.main()
