import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from werkzeug.security import generate_password_hash

from app import create_app, get_db, scheduled_pdf_completion_fields


class ScheduledPdfTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": False,
                "REQUIRE_LOGIN": True,
                "DATABASE": str(Path(self.temp_dir.name) / "test.sqlite3"),
                "UPLOAD_DIR": str(Path(self.temp_dir.name) / "uploads"),
                "SECRET_KEY": "test",
            }
        )
        self.client = self.app.test_client()
        now = datetime.now(UTC).isoformat()
        with self.app.app_context():
            get_db().execute(
                """
                INSERT INTO users(username, password_hash, is_admin, can_view_records,
                                  can_create_records, can_edit_records, can_delete_records,
                                  created_at, updated_at)
                VALUES ('planner', ?, 0, 1, 1, 1, 1, ?, ?)
                """,
                (generate_password_hash("test"), now, now),
            )
            get_db().commit()
        self.login()

    def tearDown(self):
        self.temp_dir.cleanup()

    def login(self):
        with self.client.session_transaction() as session:
            session.clear()
            session.update(logged_in=True, role="user", user_id=1, username="planner")

    def create_event(self, planned_at, description):
        response = self.client.post(
            "/scheduled/new",
            data={
                "machine_name": "Prasa testowa",
                "machine_type": "Hydrauliczna",
                "serial_number": "SD-001",
                "event_type": "Przegląd",
                "planned_at": planned_at,
                "description": description,
                "responsible_person": "Jan Kowalski",
                "repeat_interval": "0",
                "repeat_unit": "none",
            },
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            return int(get_db().execute("SELECT MAX(id) FROM scheduled_events").fetchone()[0])

    def test_pdf_exports_only_events_from_selected_month(self):
        self.create_event("2030-05-14T10:00", "Przegląd majowy")
        self.create_event("2030-06-02T11:00", "Przegląd czerwcowy")

        with self.app.app_context():
            responsible_person = get_db().execute(
                "SELECT responsible_person FROM scheduled_events WHERE description = ?",
                ("Przegląd majowy",),
            ).fetchone()["responsible_person"]
        self.assertEqual(responsible_person, "Jan Kowalski")

        response = self.client.get(
            "/scheduled/pdf?calendar_view=month&year=2030&month=5"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertEqual(response.headers["Content-Disposition"], 'attachment; filename=planowanie_miesiac_2030-05.pdf')
        self.assertTrue(response.data.startswith(b"%PDF-"))
        with self.app.app_context():
            details = get_db().execute(
                "SELECT details FROM user_activity_log WHERE action = 'export_scheduled_pdf'"
            ).fetchone()["details"]
        self.assertIn("Maj 2030", details)
        self.assertIn("Liczba zadań: 1.", details)

    def test_weekly_pdf_exports_events_in_the_selected_week(self):
        self.create_event("2030-05-14T10:00", "Przegląd tygodniowy")
        self.create_event("2030-05-21T11:00", "Przegląd następnego tygodnia")

        response = self.client.get(
            "/scheduled/pdf?calendar_view=week&iso_week=2030-W20"
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("filename=planowanie_tydzien_2030-W20.pdf", response.headers["Content-Disposition"])
        with self.app.app_context():
            details = get_db().execute(
                "SELECT details FROM user_activity_log WHERE action = 'export_scheduled_pdf' ORDER BY id DESC"
            ).fetchone()["details"]
        self.assertIn("Liczba zadań: 1.", details)

    def test_daily_view_and_pdf_are_available(self):
        page = self.client.get("/planowanie?calendar_view=day&day=2030-05-14")

        self.assertEqual(page.status_code, 200)
        self.assertIn('value="2030-05-14"', page.get_data(as_text=True))
        self.assertIn("Dzienny", page.get_data(as_text=True))

        response = self.client.get("/planowanie/pdf?calendar_view=day&day=2030-05-14")
        self.assertEqual(response.status_code, 200)
        self.assertIn("filename=planowanie_dzien_2030-05-14.pdf", response.headers["Content-Disposition"])

    def test_completed_tasks_get_checked_and_completion_time(self):
        event_id = self.create_event("2030-05-14T10:00", "Wykonany przegląd")
        self.client.post(f"/scheduled/{event_id}/done")

        with self.app.app_context():
            event = get_db().execute(
                """
                SELECT se.status, se.updated_at, rr.repaired_at, log.created_at AS completion_logged_at
                FROM scheduled_events se
                LEFT JOIN repair_records rr ON rr.id = se.repair_record_id
                LEFT JOIN user_activity_log log
                    ON log.id = (
                        SELECT MAX(id) FROM user_activity_log
                        WHERE action = 'complete_scheduled_event'
                          AND target_type = 'scheduled_event'
                          AND target_id = se.id
                    )
                WHERE se.id = ?
                """,
                (event_id,),
            ).fetchone()

        checked, completion_date, completion_time = scheduled_pdf_completion_fields(
            event["status"],
            event["repaired_at"],
            event["completion_logged_at"],
            event["updated_at"],
            "Europe/Warsaw",
        )
        self.assertTrue(checked)
        self.assertEqual(completion_date, datetime.now().strftime("%d.%m.%Y"))
        self.assertIsNotNone(completion_time)
        response = self.client.get("/scheduled/pdf?calendar_view=month&year=2030&month=5")
        self.assertEqual(response.status_code, 200)

    def test_uncompleted_task_keeps_completion_fields_blank(self):
        checked, completion_date, completion_time = scheduled_pdf_completion_fields(
            "planned",
            "2030-05-14 10:00",
            "2030-05-14T10:01:00+02:00",
            "2030-05-14T10:02:00+02:00",
            "Europe/Warsaw",
        )

        self.assertFalse(checked)
        self.assertIsNone(completion_date)
        self.assertIsNone(completion_time)


if __name__ == "__main__":
    unittest.main()
