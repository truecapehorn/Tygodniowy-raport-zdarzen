import io
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from werkzeug.security import generate_password_hash

from app import create_app, get_db


def add_user(app, user_id, username, *, edit=0, delete=0, admin=0):
    now = datetime.now(UTC).isoformat()
    with app.app_context():
        get_db().execute(
            """
            INSERT INTO users(id, username, password_hash, is_admin, can_view_records,
                              can_create_records, can_edit_records, can_delete_records,
                              created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, 1, ?, ?, ?, ?)
            """,
            (user_id, username, generate_password_hash("x"), admin, edit, delete, now, now),
        )
        get_db().commit()


class RecordTrashTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.uploads = Path(self.temp_dir.name) / "uploads"
        self.app = create_app(
            {
                "TESTING": False,
                "REQUIRE_LOGIN": True,
                "DATABASE": str(Path(self.temp_dir.name) / "t.sqlite3"),
                "UPLOAD_DIR": str(self.uploads),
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

    def create_record(self, description="Awaria do skasowania", serial="TR-001", with_file=True):
        self.login(12)
        response = self.client.post(
            "/",
            data={
                "occurrence_at": "2026-08-30T08:00",
                "machine_name": "Prasa kosz",
                "machine_type": "Hydrauliczna",
                "serial_number": serial,
                "event_type": "Awaria",
                "description": description,
                "total_cost": "123",
            },
        )
        self.assertIn(response.status_code, (200, 302))
        with self.app.app_context():
            record_id = get_db().execute(
                "SELECT id FROM repair_records WHERE description = ?", (description,)
            ).fetchone()["id"]
        if with_file:
            response = self.client.post(
                f"/api/record/{record_id}/attachments",
                data={"attachments": [(io.BytesIO(b"tajne zdjecie"), "foto.jpg")]},
                content_type="multipart/form-data",
            )
            self.assertEqual(response.status_code, 200)
        return record_id

    def fetch(self, path):
        response = self.client.get(path)
        try:
            return response.status_code, response.get_data()
        finally:
            response.close()

    def count(self, sql, *params):
        with self.app.app_context():
            return get_db().execute(sql, params).fetchone()[0]

    def test_delete_moves_record_and_files_to_trash(self):
        record_id = self.create_record()
        self.assertTrue((self.uploads / str(record_id) / "foto.jpg").exists())

        self.assertEqual(self.client.delete(f"/api/record/{record_id}").status_code, 200)

        self.assertEqual(self.count("SELECT COUNT(*) FROM repair_records WHERE id = ?", record_id), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM attachments WHERE record_id = ?", record_id), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM record_trash WHERE kind='record'"), 1)
        # file is moved, not destroyed, and no longer publicly served
        self.assertFalse((self.uploads / str(record_id)).exists())
        self.assertEqual(len(list((self.uploads / "_trash").rglob("foto.jpg"))), 1)
        self.assertEqual(self.fetch(f"/attachments/{record_id}/foto.jpg")[0], 404)

        with self.app.app_context():
            details = get_db().execute(
                "SELECT details FROM user_activity_log WHERE action = 'delete_record'"
            ).fetchone()["details"]
        self.assertIn("Prasa kosz", details)
        self.assertIn("Awaria do skasowania", details)
        self.assertIn("załączniki: 1", details)

    def test_restore_brings_back_same_id_attachments_and_files(self):
        record_id = self.create_record()
        self.client.delete(f"/api/record/{record_id}")

        self.login(11, role="admin")
        trash = self.client.get("/records/trash")
        self.assertEqual(trash.status_code, 200)
        self.assertIn("Awaria do skasowania", trash.get_data(as_text=True))
        trash_id = self.count("SELECT id FROM record_trash")
        response = self.client.post(f"/records/trash/{trash_id}/restore", follow_redirects=True)
        self.assertIn(f"Przywrócono rekord #{record_id}", response.get_data(as_text=True))

        self.assertEqual(self.count("SELECT COUNT(*) FROM repair_records WHERE id = ?", record_id), 1)
        self.assertEqual(self.count("SELECT COUNT(*) FROM attachments WHERE record_id = ?", record_id), 1)
        self.assertEqual(self.fetch(f"/attachments/{record_id}/foto.jpg"), (200, b"tajne zdjecie"))
        self.assertNotIn("Awaria do skasowania", self.client.get("/records/trash").get_data(as_text=True))
        self.assertEqual(
            self.count("SELECT COUNT(*) FROM user_activity_log WHERE action = 'restore_record'"), 1
        )

    def test_restore_renumbers_when_week_sequence_was_reused(self):
        record_id = self.create_record(with_file=False)
        original = self.count("SELECT week_sequence FROM repair_records WHERE id = ?", record_id)
        self.client.delete(f"/api/record/{record_id}")
        # a new record in the same week takes over the freed sequence number
        new_id = self.create_record(description="Nowy rekord", serial="TR-002", with_file=False)
        self.assertEqual(
            self.count("SELECT week_sequence FROM repair_records WHERE id = ?", new_id), original
        )
        self.login(11, role="admin")
        trash_id = self.count("SELECT id FROM record_trash")
        self.client.post(f"/records/trash/{trash_id}/restore")
        restored = self.count("SELECT week_sequence FROM repair_records WHERE id = ?", record_id)
        self.assertNotEqual(restored, original)

    def test_only_admin_sees_trash_and_restores(self):
        record_id = self.create_record(with_file=False)
        self.client.delete(f"/api/record/{record_id}")
        trash_id = self.count("SELECT id FROM record_trash")
        self.login(12)  # has delete permission but is not admin
        self.assertEqual(self.client.get("/records/trash").status_code, 302)
        self.client.post(f"/records/trash/{trash_id}/restore")
        self.client.post("/records/trash/clear")
        self.assertEqual(self.count("SELECT COUNT(*) FROM repair_records WHERE id = ?", record_id), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM record_trash WHERE id = ?", trash_id), 1)

    def test_clear_trash_permanently_removes_items_and_files(self):
        record_id = self.create_record()
        self.client.delete(f"/api/record/{record_id}")
        trash_id = self.count("SELECT id FROM record_trash")
        self.login(11, role="admin")

        page = self.client.get("/records/trash").get_data(as_text=True)
        self.assertIn("Wyczyść kosz", page)
        response = self.client.post("/records/trash/clear", follow_redirects=True)

        self.assertIn("Usunięto elementów: 1", response.get_data(as_text=True))
        self.assertEqual(self.count("SELECT COUNT(*) FROM record_trash WHERE id = ?", trash_id), 0)
        self.assertFalse((self.uploads / "_trash" / str(trash_id)).exists())
        self.assertEqual(self.client.get("/records/trash").status_code, 200)

    def test_user_without_delete_permission_cannot_delete(self):
        record_id = self.create_record(with_file=False)
        self.login(13)
        self.assertEqual(self.client.delete(f"/api/record/{record_id}").status_code, 403)
        self.assertEqual(self.count("SELECT COUNT(*) FROM repair_records WHERE id = ?", record_id), 1)

    def test_attachment_delete_and_restore(self):
        record_id = self.create_record()
        attachment_id = self.count("SELECT id FROM attachments WHERE record_id = ?", record_id)
        self.assertEqual(self.client.delete(f"/api/attachment/{attachment_id}").status_code, 200)
        self.assertEqual(self.count("SELECT COUNT(*) FROM attachments WHERE record_id = ?", record_id), 0)
        self.assertEqual(self.fetch(f"/attachments/{record_id}/foto.jpg")[0], 404)

        self.login(11, role="admin")
        trash_id = self.count("SELECT id FROM record_trash WHERE kind = 'attachment'")
        self.client.post(f"/records/trash/{trash_id}/restore")
        self.assertEqual(self.count("SELECT COUNT(*) FROM attachments WHERE record_id = ?", record_id), 1)
        self.assertEqual(self.fetch(f"/attachments/{record_id}/foto.jpg"), (200, b"tajne zdjecie"))

    def test_cannot_restore_record_whose_machine_was_deleted(self):
        record_id = self.create_record(with_file=False)
        self.client.delete(f"/api/record/{record_id}")
        with self.app.app_context():
            db = get_db()
            db.execute("DELETE FROM scheduled_events")
            db.execute("DELETE FROM machines")
            db.commit()
        self.login(11, role="admin")
        trash_id = self.count("SELECT id FROM record_trash")
        response = self.client.post(f"/records/trash/{trash_id}/restore", follow_redirects=True)
        self.assertIn("maszyna", response.get_data(as_text=True).lower())
        self.assertEqual(self.count("SELECT COUNT(*) FROM repair_records"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM record_trash WHERE restored_at IS NULL"), 1)

    def test_undo_completion_sends_record_to_trash_and_it_can_be_restored(self):
        self.login(12)
        self.client.post(
            "/scheduled/new",
            data={
                "machine_name": "Prasa plan",
                "machine_type": "Hydrauliczna",
                "serial_number": "TR-PL",
                "event_type": "Przegląd",
                "planned_at": "2020-05-14T10:00",
                "description": "Przegląd z rekordem",
                "repeat_interval": "0",
                "repeat_unit": "none",
            },
        )
        event_id = self.count("SELECT MAX(id) FROM scheduled_events")
        self.client.post(f"/scheduled/{event_id}/done")
        record_id = self.count("SELECT repair_record_id FROM scheduled_events WHERE id = ?", event_id)
        self.assertIsNotNone(record_id)
        self.client.post(
            f"/api/record/{record_id}/attachments",
            data={"attachments": [(io.BytesIO(b"raport"), "raport.pdf")]},
            content_type="multipart/form-data",
        )

        self.client.post(f"/scheduled/{event_id}/undo")
        self.assertEqual(self.count("SELECT COUNT(*) FROM repair_records WHERE id = ?", record_id), 0)
        self.assertEqual(self.count("SELECT status FROM scheduled_events WHERE id = ?", event_id), "planned")
        self.assertEqual(len(list((self.uploads / "_trash").rglob("raport.pdf"))), 1)
        reason = self.count("SELECT reason FROM record_trash WHERE kind = 'record'")
        self.assertEqual(reason, f"undo_completion:{event_id}")

        self.login(11, role="admin")
        trash_id = self.count("SELECT id FROM record_trash WHERE kind = 'record'")
        self.client.post(f"/records/trash/{trash_id}/restore")
        self.assertEqual(self.count("SELECT COUNT(*) FROM repair_records WHERE id = ?", record_id), 1)
        self.assertEqual(self.fetch(f"/attachments/{record_id}/raport.pdf"), (200, b"raport"))


if __name__ == "__main__":
    unittest.main()
