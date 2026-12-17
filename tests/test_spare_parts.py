import io
import json
import tempfile
import unittest
from pathlib import Path

from app import create_app, get_db, init_db, restore_from_record_trash

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16


class SparePartsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.app = create_app({"TESTING": True, "DATABASE": str(root / "t.sqlite3"),
                               "UPLOAD_DIR": str(root / "uploads")})
        self.ctx = self.app.app_context()
        self.ctx.push()
        init_db()
        self.client = self.app.test_client()
        db = get_db()
        self.machine = db.execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Prasa', 'P1', 'S1')").lastrowid
        db.commit()

    def tearDown(self):
        self.ctx.pop()
        self.tmp.cleanup()

    def add_part(self, quantity=10, minimum=2, **extra):
        data = {"machine_id": self.machine, "name": "Łożysko", "quantity": quantity,
                "min_quantity": minimum, **extra}
        return self.client.post("/parts/new", data=data, content_type="multipart/form-data",
                                follow_redirects=True)

    def part(self):
        return get_db().execute("SELECT * FROM spare_parts").fetchone()

    def record(self, used=None, **extra):
        data = {"machine_name": "Prasa", "machine_type": "P1", "serial_number": "S1",
                "occurrence_at": "01-12-2026 08:00", "event_type": "Awaria", "description": "test", **extra}
        if used is not None:
            data["used_parts"] = json.dumps(used)
        return data

    def create_record(self, quantity):
        self.client.post("/new", data=self.record([{"part_id": self.part()["id"], "quantity": quantity}]))
        return get_db().execute("SELECT MAX(id) FROM repair_records").fetchone()[0]

    def test_add_edit_delete(self):
        self.add_part()
        part_id = self.part()["id"]
        self.client.post(f"/parts/{part_id}/edit", data={
            "machine_id": self.machine, "name": "Łożysko 6204", "quantity": 4, "min_quantity": 1})
        self.assertEqual((self.part()["name"], self.part()["quantity"]), ("Łożysko 6204", 4))
        self.client.post(f"/parts/{part_id}/stock", data={"amount": 9, "direction": "-"})
        self.assertEqual(self.part()["quantity"], 4)
        self.client.post(f"/parts/{part_id}/delete")
        self.assertIsNone(self.part())

    def test_part_form_places_image_dropzone_after_description(self):
        response = self.client.get("/parts/new")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertGreater(page.index('id="part-image-zone"'), page.index('id="notes"'))
        self.assertIn('id="image" name="image" type="file" accept="image/*"', page)
        self.assertIn("event.dataTransfer.files[0]", page)
        self.assertIn("event.clipboardData?.files[0]", page)

    def test_image_validation(self):
        for content, name in ((PNG, "a.svg"), (b"<script>", "a.png")):
            self.add_part(image=(io.BytesIO(content), name))
            self.assertIsNone(self.part())
        self.add_part(image=(io.BytesIO(PNG), "../zdj.png"))
        self.assertTrue((Path(self.app.config["UPLOAD_DIR"]) / "parts" / self.part()["image"]).is_file())
        response = self.client.get(f"/parts/{self.part()['id']}/image")
        self.assertEqual(response.data, PNG)
        response.close()

    def test_usage_edit_delete_and_restore(self):
        self.add_part()
        record_id = self.create_record(3)
        part_id = self.part()["id"]
        self.assertEqual(self.part()["quantity"], 7)
        url = f"/api/record/{record_id}"
        self.client.patch(url, json=self.record())  # edycja bez pola części
        self.client.patch(url, json=self.record([{"part_id": part_id, "quantity": 3}]))
        self.assertEqual(self.part()["quantity"], 7)
        self.client.patch(url, json=self.record([{"part_id": part_id, "quantity": 5}]))
        self.assertEqual(self.part()["quantity"], 5)
        self.assertEqual(self.client.get(url).json["used_parts"][0]["quantity"], 5)
        self.client.patch(url, json=self.record([]))
        self.assertEqual(self.part()["quantity"], 10)
        self.client.patch(url, json=self.record([{"part_id": part_id, "quantity": 4}]))
        self.client.delete(url)
        self.assertEqual(self.part()["quantity"], 10)
        with self.app.test_request_context():
            restore_from_record_trash(get_db().execute("SELECT id FROM record_trash").fetchone()[0])
        self.assertEqual(self.part()["quantity"], 6)

    def test_shortage_blocks_whole_record(self):
        self.add_part(quantity=2)
        response = self.client.post("/new", data=self.record([{"part_id": self.part()["id"], "quantity": 3}]))
        self.assertIn("Za mało części", response.get_data(as_text=True))
        self.assertEqual(self.part()["quantity"], 2)
        self.assertEqual(get_db().execute("SELECT COUNT(*) FROM repair_records").fetchone()[0], 0)

    def test_low_stock_detection(self):
        self.add_part(quantity=3, minimum=2)
        response = self.client.post(
            "/new", data=self.record([{"part_id": self.part()["id"], "quantity": 1}]), follow_redirects=True)
        self.assertIn("Niski stan części", response.get_data(as_text=True))
        self.assertIn("poniżej minimum: 1", self.client.get("/parts").get_data(as_text=True))
        page = self.client.get(f"/parts/machine/{self.machine}?low=1&q=łoż").get_data(as_text=True)
        self.assertIn("Łożysko", page)

    def test_new_name_goes_to_catalog_and_text(self):
        self.client.post("/new", data=self.record([{"new_name": "Pasek"}], replaced_parts="śruby"))
        self.assertEqual((self.part()["name"], self.part()["quantity"]), ("Pasek", 0))
        text = get_db().execute("SELECT replaced_parts FROM repair_records").fetchone()[0]
        self.assertEqual(text, "śruby\nPasek")

    def test_delete_machine_removes_parts(self):
        self.add_part()
        self.create_record(1)
        with self.client.session_transaction() as session:
            session["role"] = "admin"
        self.client.post(f"/admin/machines/{self.machine}/delete")
        self.assertIsNone(self.part())


if __name__ == "__main__":
    unittest.main()
