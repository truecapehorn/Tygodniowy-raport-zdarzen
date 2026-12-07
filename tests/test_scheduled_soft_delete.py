import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from werkzeug.security import generate_password_hash

from app import create_app, get_db

EVENT_FORM = {
    "machine_name": "Prasa testowa",
    "machine_type": "Hydrauliczna",
    "serial_number": "SD-001",
    "event_type": "Przegląd",
    "planned_at": "2030-05-14T10:00",
    "description": "Przegląd do skasowania",
    "repeat_interval": "0",
    "repeat_unit": "none",
}


def add_user(app, user_id, username, *, edit=0, delete=0, admin=0):
    with app.app_context():
        get_db().execute(
            """
            INSERT INTO users(id, username, password_hash, is_admin, can_view_records,
                              can_create_records, can_edit_records, can_delete_records,
                              created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, 1, ?, ?, ?, ?)
            """,
            (
                user_id, username, generate_password_hash("x"), admin, edit, delete,
                datetime.now(UTC).isoformat(), datetime.now(UTC).isoformat(),
            ),
        )
        get_db().commit()


class ScheduledSoftDeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": False,
                "REQUIRE_LOGIN": True,
                "DATABASE": str(Path(self.temp_dir.name) / "t.sqlite3"),
                "UPLOAD_DIR": str(Path(self.temp_dir.name) / "uploads"),
                "SECRET_KEY": "test",
            }
        )
        self.client = self.app.test_client()
        add_user(self.app, 11, "admin2", admin=1, edit=1, delete=1)
        add_user(self.app, 12, "deleter", edit=1, delete=1)
        add_user(self.app, 13, "editor", edit=1, delete=0)

    def tearDown(self):
        self.temp_dir.cleanup()

    def login(self, user_id, role="user"):
        with self.client.session_transaction() as session:
            session.clear()
            session["logged_in"] = True
            session["role"] = role
            session["user_id"] = user_id

    def create_event(self, **overrides):
        self.login(12)
        response = self.client.post("/scheduled/new", data={**EVENT_FORM, **overrides})
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            return get_db().execute("SELECT MAX(id) FROM scheduled_events").fetchone()[0]

    def row(self, event_id):
        with self.app.app_context():
            return get_db().execute(
                "SELECT * FROM scheduled_events WHERE id = ?", (event_id,)
            ).fetchone()

    def test_delete_is_soft_and_logged_with_details(self):
        event_id = self.create_event()
        self.login(12)
        self.client.post(f"/scheduled/{event_id}/delete")

        row = self.row(event_id)
        self.assertIsNotNone(row, "wiersz nie może być fizycznie usunięty")
        self.assertIsNotNone(row["deleted_at"])
        self.assertEqual(row["deleted_by_user_id"], 12)

        page = self.client.get("/scheduled").get_data(as_text=True)
        self.assertNotIn("Przegląd do skasowania", page)
        self.assertEqual(self.client.get("/api/scheduled-events").get_json(), [])
        self.assertEqual(self.client.get(f"/api/scheduled-events/{event_id}").status_code, 404)

        with self.app.app_context():
            details = get_db().execute(
                "SELECT details FROM user_activity_log WHERE action = 'delete_scheduled_event'"
            ).fetchone()["details"]
        self.assertIn("Prasa testowa", details)
        self.assertIn("Przegląd do skasowania", details)
        self.assertIn("2030-05-14", details)

    def test_deleted_event_cannot_be_completed_edited_or_deleted_again(self):
        event_id = self.create_event()
        self.login(12)
        self.client.post(f"/scheduled/{event_id}/delete")
        self.client.post(f"/scheduled/{event_id}/done")
        self.client.post(f"/scheduled/{event_id}/edit", data={"description": "zmiana"})
        self.assertEqual(self.client.delete(f"/api/scheduled-events/{event_id}").status_code, 404)
        row = self.row(event_id)
        self.assertEqual(row["status"], "planned")
        self.assertEqual(row["description"], "Przegląd do skasowania")

    def test_only_admin_can_see_trash_and_restore(self):
        event_id = self.create_event()
        self.login(12)
        self.client.post(f"/scheduled/{event_id}/delete")

        # non-admin deleter is refused
        self.assertEqual(self.client.get("/scheduled/trash").status_code, 302)
        self.client.post(f"/scheduled/{event_id}/restore")
        self.client.post("/scheduled/trash/clear")
        self.assertIsNotNone(self.row(event_id)["deleted_at"])

        self.login(11, role="admin")
        trash = self.client.get("/scheduled/trash")
        self.assertEqual(trash.status_code, 200)
        self.assertIn("Przegląd do skasowania", trash.get_data(as_text=True))
        self.client.post(f"/scheduled/{event_id}/restore")
        self.assertIsNone(self.row(event_id)["deleted_at"])
        self.assertIn("Przegląd do skasowania", self.client.get("/scheduled").get_data(as_text=True))
        with self.app.app_context():
            actions = [
                r["action"] for r in get_db().execute("SELECT action FROM user_activity_log")
            ]
        self.assertIn("restore_scheduled_event", actions)

    def test_clear_trash_removes_visible_deleted_events_only(self):
        shared_event_id = self.create_event()
        private_event_id = self.create_event(
            event_type="Własne", description="Prywatne zdarzenie innego użytkownika"
        )
        self.login(12)
        self.client.post(f"/scheduled/{shared_event_id}/delete")
        self.client.post(f"/scheduled/{private_event_id}/delete")

        self.login(11, role="admin")
        page = self.client.get("/scheduled/trash").get_data(as_text=True)
        self.assertIn("Wyczyść kosz", page)
        self.assertNotIn("Prywatne zdarzenie innego użytkownika", page)
        response = self.client.post("/scheduled/trash/clear", follow_redirects=True)

        self.assertIn("Usunięto zdarzeń: 1", response.get_data(as_text=True))
        self.assertIsNone(self.row(shared_event_id))
        self.assertIsNotNone(self.row(private_event_id)["deleted_at"])

    def test_user_without_delete_permission_cannot_delete(self):
        event_id = self.create_event()
        self.login(13)
        self.client.post(f"/scheduled/{event_id}/delete")
        self.assertEqual(self.client.delete(f"/api/scheduled-events/{event_id}").status_code, 403)
        self.assertIsNone(self.row(event_id)["deleted_at"])

    def test_undo_completion_requires_delete_permission(self):
        event_id = self.create_event(planned_at="2020-05-14T10:00")
        self.login(12)
        self.client.post(f"/scheduled/{event_id}/done")
        done = self.row(event_id)
        self.assertEqual(done["status"], "done")
        self.assertIsNotNone(done["repair_record_id"])

        # editor (edit only) can no longer undo, so the register record survives
        self.login(13)
        self.client.post(f"/scheduled/{event_id}/undo")
        still_done = self.row(event_id)
        self.assertEqual(still_done["status"], "done")
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM repair_records WHERE id = ?", (done["repair_record_id"],)
            ).fetchone()[0]
        self.assertEqual(count, 1)

        # a user with delete permission still can
        self.login(12)
        self.client.post(f"/scheduled/{event_id}/undo")
        self.assertEqual(self.row(event_id)["status"], "planned")

    def test_soft_deleted_done_event_is_not_rematerialized(self):
        from app import init_db

        event_id = self.create_event(event_type="Własne")
        self.login(12)
        self.client.post(f"/scheduled/{event_id}/done")
        self.client.post(f"/scheduled/{event_id}/delete")
        with self.app.app_context():
            init_db()
        self.assertIsNotNone(self.row(event_id)["deleted_at"])

    def test_private_events_stay_out_of_other_admins_trash(self):
        event_id = self.create_event(event_type="Własne", description="Prywatne notatki")
        self.login(12)
        self.client.post(f"/scheduled/{event_id}/delete")
        self.login(11, role="admin")
        self.assertNotIn("Prywatne notatki", self.client.get("/scheduled/trash").get_data(as_text=True))
        self.client.post(f"/scheduled/{event_id}/restore")
        self.assertIsNotNone(self.row(event_id)["deleted_at"])


if __name__ == "__main__":
    unittest.main()
