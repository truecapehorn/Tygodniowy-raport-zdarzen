import io
import json
import tempfile
import unittest
from pathlib import Path

from app import create_app, get_db, init_db, restore_from_record_trash
from openpyxl import Workbook, load_workbook
from parts import migrate_legacy_image_directories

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

    def test_spare_parts_access_uses_user_permissions(self):
        self.add_part()
        part_id = self.part()["id"]
        self.app.config.update(TESTING=False, REQUIRE_LOGIN=False)

        self.assertNotIn('href="/parts"', self.client.get("/").get_data(as_text=True))
        guest_paths = (
            "/parts",
            "/parts/list",
            f"/parts/machine/{self.machine}",
            "/api/parts",
            "/api/parts/duplicates",
            "/mobile/parts",
            "/mobile/api/machines",
            f"/parts/{part_id}/image",
        )
        for path in guest_paths:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.post("/mobile/api/export").status_code, 403)

        def create_user(username, *, can_view=0, can_create=0, can_edit=0, can_delete=0):
            cursor = get_db().execute(
                """
                INSERT INTO users(
                    username, password_hash, can_view_records, can_create_records,
                    can_edit_records, can_delete_records, created_at, updated_at
                ) VALUES (?, 'unused', ?, ?, ?, ?, '2026-01-01', '2026-01-01')
                """,
                (username, can_view, can_create, can_edit, can_delete),
            )
            get_db().commit()
            return cursor.lastrowid

        viewer_id = create_user("viewer", can_view=1)
        with self.client.session_transaction() as session:
            session.update(
                logged_in=True, role="user", user_id=viewer_id, username="viewer"
            )

        for path in (
            "/parts",
            "/parts/list",
            f"/parts/machine/{self.machine}",
            "/api/parts",
            "/api/parts/duplicates",
            "/mobile/parts",
            "/mobile/api/machines",
        ):
            with self.subTest(viewer_path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        self.assertIn('href="/parts"', self.client.get("/").get_data(as_text=True))
        self.assertEqual(self.client.get("/parts/new").status_code, 403)
        self.assertEqual(self.client.post("/parts/new").status_code, 403)
        self.assertEqual(self.client.post(f"/parts/{part_id}/delete").status_code, 403)
        self.assertIsNotNone(self.part())

        editor_id = create_user("editor", can_edit=1)
        with self.client.session_transaction() as session:
            session.update(
                logged_in=True, role="user", user_id=editor_id, username="editor"
            )
        self.assertEqual(self.client.get("/parts").status_code, 200)
        self.assertEqual(self.client.get(f"/parts/{part_id}/edit").status_code, 200)
        self.assertEqual(self.client.get("/parts/new").status_code, 403)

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

    def test_edit_form_searchable_picker_lists_all_machines_and_saves_selection(self):
        self.add_part()
        part_id = self.part()["id"]
        second_machine = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Tokarka', 'T1', 'S2')"
        ).lastrowid
        third_machine = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Frezarka', 'F1', 'S3')"
        ).lastrowid
        get_db().execute(
            "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
            (part_id, second_machine),
        )
        get_db().commit()

        page = self.client.get(f"/parts/{part_id}/edit").get_data(as_text=True)
        self.assertIn('id="part-machines-dialog" class="machine-picker-dialog"', page)
        self.assertIn('id="part-machines-search" type="search"', page)
        self.assertIn("Wpisz nazwę, typ lub numer seryjny", page)
        self.assertRegex(page, rf'value="{self.machine}"\s+checked')
        self.assertRegex(page, rf'value="{second_machine}"\s+checked')
        self.assertRegex(page, rf'value="{third_machine}"\s*>')
        self.assertIn("Lista zawiera wszystkie maszyny.", page)

        response = self.client.post(f"/parts/{part_id}/edit", data={
            "machine_assignments": "1",
            "machine_ids": [str(second_machine), str(third_machine)],
            "name": "Łożysko",
            "quantity": "10",
            "min_quantity": "2",
        })

        self.assertEqual(response.status_code, 302)
        assigned = get_db().execute(
            "SELECT machine_id FROM spare_part_machines WHERE part_id = ? ORDER BY machine_id",
            (part_id,),
        ).fetchall()
        self.assertEqual([row["machine_id"] for row in assigned], [second_machine, third_machine])
        self.assertEqual(self.part()["machine_id"], second_machine)

    def test_edit_form_rejects_removing_all_machine_assignments(self):
        self.add_part()
        part_id = self.part()["id"]

        response = self.client.post(f"/parts/{part_id}/edit", data={
            "machine_assignments": "1",
            "name": "Łożysko",
            "quantity": "10",
            "min_quantity": "2",
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn("Przypisz część co najmniej do jednej maszyny.", response.get_data(as_text=True))
        assigned = get_db().execute(
            "SELECT machine_id FROM spare_part_machines WHERE part_id = ?", (part_id,)
        ).fetchall()
        self.assertEqual([row["machine_id"] for row in assigned], [self.machine])

    def test_part_form_places_image_dropzone_after_description(self):
        response = self.client.get("/parts/new")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("/api/parts/duplicates?", page)
        self.assertIn("Czy mimo to dodać ją jako osobną część?", page)
        self.assertGreater(page.index('id="part-image-zone"'), page.index('id="notes"'))
        self.assertIn('id="part-files" name="files" type="file" multiple', page)
        self.assertIn("PDF, arkusze, pliki tekstowe", page)
        self.assertIn("Array.from(event.dataTransfer.files)", page)
        self.assertIn("event.clipboardData?.files", page)

    def test_existing_images_can_be_selected_and_deleted_in_edit_form(self):
        self.client.post("/parts/new", data={
            "machine_id": self.machine,
            "name": "Łożysko",
            "quantity": 10,
            "min_quantity": 2,
            "images": [
                (io.BytesIO(PNG), "pierwsze.png"),
                (io.BytesIO(PNG), "drugie.png"),
            ],
        }, content_type="multipart/form-data")
        part_id = self.part()["id"]
        images = get_db().execute(
            "SELECT id, filename FROM spare_part_images WHERE part_id = ? ORDER BY id",
            (part_id,),
        ).fetchall()

        page = self.client.get(f"/parts/{part_id}/edit").get_data(as_text=True)
        self.assertIn('class="part-image-preview existing-image"', page)
        self.assertIn('id="delete-selected-images"', page)
        self.assertIn("Usuń zaznaczone zdjęcia", page)
        self.assertIn("aria-checked=\"false\"", page)
        self.assertIn("btn-sm part-delete-images-button", page)
        self.assertRegex(page, r'id="delete-selected-images"[^>]*hidden')

        response = self.client.delete(f"/api/parts/{part_id}/images/{images[0]['id']}")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["deleted"])
        remaining = get_db().execute(
            "SELECT id, filename FROM spare_part_images WHERE part_id = ?",
            (part_id,),
        ).fetchall()
        self.assertEqual([row["id"] for row in remaining], [images[1]["id"]])

    def test_part_duplicate_check_matches_normalized_name_or_sku(self):
        self.add_part(sku="LOZ-6204")

        by_name = self.client.get(
            "/api/parts/duplicates", query_string={"name": "Lozysko", "sku": "OTHER"}
        ).get_json()
        by_sku = self.client.get(
            "/api/parts/duplicates", query_string={"name": "Inna nazwa", "sku": "loz 6204"}
        ).get_json()

        self.assertEqual([row["id"] for row in by_name], [self.part()["id"]])
        self.assertEqual([row["id"] for row in by_sku], [self.part()["id"]])
        self.assertEqual(by_name[0]["machine_names"], "Prasa")
        self.assertEqual(self.client.get(
            "/api/parts/duplicates", query_string={"name": "Inna część", "sku": "OTHER"}
        ).get_json(), [])

    def test_part_list_row_opens_full_details_with_permitted_actions(self):
        self.add_part(sku="LOZ-6204", category="Łożyska", unit="kpl.", unit_cost="12.50",
                      location="Magazyn A", notes="Zapas krytyczny")
        page = self.client.get(f"/parts/machine/{self.machine}").get_data(as_text=True)
        self.assertIn('class="part-detail-row" tabindex="0" aria-haspopup="dialog"', page)
        table = page[page.index('<table class="parts-sortable">'):page.index("</table>")]
        self.assertIn(">ID (NR)", table)
        self.assertLess(table.index(">ID (NR)"), table.index(">Zdjęcie"))
        self.assertNotIn("Koszt netto [PLN]", table)
        self.assertIn(
            f'<td class="parts-id-column" data-sort-value="{self.part()["id"]}">'
            f'{self.part()["id"]}</td>',
            table,
        )
        self.assertNotIn(">Edytuj</a>", table)
        self.assertNotIn(">Usuń</button>", table)
        for field in ("data-sku=\"LOZ-6204\"", "data-category=\"Łożyska\"",
                      "data-unit-cost=\"12.50\"", "data-location=\"Magazyn A\"",
                      "data-notes=\"Zapas krytyczny\""):
            self.assertIn(field, page)
        for detail in ("part-modal-id", "part-modal-machine", "part-modal-quantity",
                       "part-modal-min-quantity", "part-modal-created-at", "part-modal-updated-at"):
            self.assertIn(f'id="{detail}"', page)
        modal_start = page.index('<div class="modal-backdrop" id="part-details-modal"')
        modal_end = page.index("</script>", modal_start)
        modal = page[modal_start:modal_end]
        self.assertNotIn('id="part-modal-stock-form"', modal)
        self.assertNotIn('aria-label="Zwiększ stan"', modal)
        self.assertLess(modal.index('id="part-modal-delete-form"'), modal.index('id="part-modal-edit"'))
        self.assertLess(modal.index('id="part-modal-edit"'), modal.index('id="part-modal-copy"'))
        self.assertIn('id="part-modal-edit"', page)
        self.assertIn('type="submit">Usuń</button>', modal)
        self.assertIn('id="part-modal-edit" href="#">Edytuj</a>', modal)

    def test_parts_catalog_lists_assignments_and_filters_parts(self):
        self.add_part(quantity=1, minimum=1, sku="LOZ-6204", category="Łożyska",
                      location="Magazyn A", notes="Zapas krytyczny")
        low_stock_part_id = self.part()["id"]
        second_machine = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Tokarka', 'T1', 'S2')"
        ).lastrowid
        get_db().execute(
            "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
            (low_stock_part_id, second_machine),
        )
        get_db().commit()
        self.client.post("/parts/new", data={
            "machine_id": second_machine, "name": "Pasek", "quantity": 8,
            "min_quantity": 1, "sku": "BELT-7",
        })

        page = self.client.get("/parts/list").get_data(as_text=True)

        self.assertIn("Części zamienne — maszyny", page)
        self.assertIn("Części zamienne — lista", page)
        self.assertIn('aria-current="page">Części zamienne — lista</a>', page)
        self.assertIn('class="parts-sort-button">Nazwa', page)
        self.assertIn('class="parts-sort-button">Maszyna', page)
        self.assertIn('data-machine="Prasa · P1 · S1, Tokarka · T1 · S2"', page)
        self.assertIn('data-sku="LOZ-6204"', page)
        table = page[page.index('<table class="parts-sortable">'):page.index("</table>")]
        self.assertIn(">ID (NR)", table)
        self.assertLess(table.index(">ID (NR)"), table.index(">Zdjęcie"))
        self.assertNotIn("Koszt netto [PLN]", table)
        self.assertIn('id="part-details-modal"', page)
        self.assertIn('id="part-modal-edit"', page)
        self.assertIn('href="/mobile/parts"', page)
        self.assertIn("Dodawanie części z telefonu", page)

        machine_filter = self.client.get("/parts/list", query_string={"q": "Tokarka"}).get_data(as_text=True)
        self.assertIn("Łożysko", machine_filter)
        self.assertIn("Pasek", machine_filter)
        low_filter = self.client.get("/parts/list", query_string={"low": "1"}).get_data(as_text=True)
        self.assertIn("Łożysko", low_filter)
        self.assertNotIn(">Pasek</td>", low_filter)
        self.assertIn('href="/mobile/parts"', low_filter)
        self.assertIn("Dodawanie części z telefonu", low_filter)

    def test_parts_tables_expose_sorting_controls(self):
        self.add_part(unit_cost="12.50")
        pages = (
            (self.client.get("/parts").get_data(as_text=True), 7),
            (self.client.get("/parts/list").get_data(as_text=True), 8),
            (self.client.get(f"/parts/machine/{self.machine}").get_data(as_text=True), 6),
        )
        for page, sortable_columns in pages:
            with self.subTest(sortable_columns=sortable_columns):
                self.assertEqual(page.count('class="parts-sort-button"'), sortable_columns)
                self.assertIn('aria-sort="none"', page)
                self.assertIn('/static/js/parts_sort.js', page)
        catalog_table = pages[1][0][pages[1][0].index('<table class="parts-sortable">'):pages[1][0].index("</table>")]
        self.assertIn('data-sort-value="1">1</td>', catalog_table)
        self.assertNotIn("Koszt netto [PLN]", catalog_table)
        self.assertIn('data-sort-type="number"', catalog_table)
        self.assertIn('data-unit-cost="12.50"', pages[1][0])
        self.assertIn('data-sort-value="10.0"', pages[2][0])

    def test_part_copy_assigns_same_part_and_shared_stock_to_another_machine(self):
        self.add_part(sku="LOZ-6204", category="Łożyska", unit="kpl.", unit_cost="12.50",
                      location="Magazyn A", notes="Zapas krytyczny",
                      image=(io.BytesIO(PNG), "łożysko.png"))
        original = self.part()
        original_images = get_db().execute(
            "SELECT filename FROM spare_part_images WHERE part_id = ?", (original["id"],)
        ).fetchall()
        target_id = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Tokarka', 'T1', 'S2')"
        ).lastrowid
        get_db().commit()

        form = self.client.get(f"/parts/{original['id']}/copy")
        self.assertEqual(form.status_code, 200)
        form_page = form.get_data(as_text=True)
        self.assertIn(f'type="checkbox" name="machine_ids"', form_page)
        self.assertRegex(form_page, rf'name="machine_ids"\s+value="{self.machine}"\s+checked')
        self.assertIn(f'value="{target_id}"', form_page)
        self.assertIn('id="copy-machine-dialog" class="machine-picker-dialog"', form_page)
        response = self.client.post(f"/parts/{original['id']}/copy", data={
            "machine_assignments": "1",
            "machine_ids": [str(self.machine), str(target_id)],
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, f"/parts/machine/{target_id}")

        db = get_db()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM spare_parts").fetchone()[0], 1)
        assigned = db.execute(
            "SELECT part_id FROM spare_part_machines WHERE machine_id = ?", (target_id,)
        ).fetchone()
        self.assertEqual(assigned["part_id"], original["id"])
        self.assertEqual(db.execute(
            "SELECT COUNT(*) FROM spare_part_images WHERE part_id = ?", (original["id"],)
        ).fetchone()[0], len(original_images))

        target_page = self.client.get(f"/parts/machine/{target_id}").get_data(as_text=True)
        self.assertIn('data-quantity="10"', target_page)
        target = get_db().execute(
            "SELECT name, machine_type, serial_number FROM machines WHERE id = ?", (target_id,)
        ).fetchone()
        catalog = self.client.get("/api/parts", query_string={
            "machine_name": target["name"],
            "machine_type": target["machine_type"],
            "serial_number": target["serial_number"],
        }).get_json()
        self.assertTrue(next(row for row in catalog if row["id"] == original["id"])["own"])
        self.client.post(f"/parts/{original['id']}/stock", data={"amount": 3, "direction": "-"})
        self.assertEqual(db.execute(
            "SELECT quantity FROM spare_parts WHERE id = ?", (original["id"],)
        ).fetchone()["quantity"], 7)
        for machine_id in (self.machine, target_id):
            page = self.client.get(f"/parts/machine/{machine_id}").get_data(as_text=True)
            self.assertIn('data-quantity="7"', page)

    def test_part_copy_rejects_source_machine_as_destination(self):
        self.add_part()
        response = self.client.post(
            f"/parts/{self.part()['id']}/copy", data={"machine_id": self.machine}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(get_db().execute("SELECT COUNT(*) FROM spare_parts").fetchone()[0], 1)

    def test_part_copy_picker_shows_assigned_machines_selected_and_allows_unassigning(self):
        self.add_part()
        part_id = self.part()["id"]
        assigned_machine = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Tokarka', 'T1', 'S2')"
        ).lastrowid
        available_machine = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Frezarka', 'F1', 'S3')"
        ).lastrowid
        get_db().execute(
            "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
            (part_id, assigned_machine),
        )
        get_db().commit()

        page = self.client.get(f"/parts/{part_id}/copy").get_data(as_text=True)

        self.assertRegex(page, rf'value="{self.machine}"\s+checked')
        self.assertRegex(page, rf'value="{assigned_machine}"\s+checked')
        self.assertRegex(page, rf'value="{available_machine}"[^>]*>')
        self.assertNotIn("disabled", page[page.index('id="copy-machine-dialog"'):])

        response = self.client.post(f"/parts/{part_id}/copy", data={
            "machine_assignments": "1",
            "machine_ids": [str(self.machine), str(available_machine)],
        })

        self.assertEqual(response.status_code, 302)
        assigned_ids = get_db().execute(
            "SELECT machine_id FROM spare_part_machines WHERE part_id = ? ORDER BY machine_id",
            (part_id,),
        ).fetchall()
        self.assertEqual([row["machine_id"] for row in assigned_ids], [self.machine, available_machine])
        self.assertEqual(
            get_db().execute("SELECT machine_id FROM spare_parts WHERE id = ?", (part_id,)).fetchone()[0],
            self.machine,
        )

    def test_part_copy_requires_at_least_one_machine_assignment(self):
        self.add_part()
        part_id = self.part()["id"]

        response = self.client.post(f"/parts/{part_id}/copy", data={
            "machine_assignments": "1",
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn("Przypisz część co najmniej do jednej maszyny.", response.get_data(as_text=True))
        assigned_ids = get_db().execute(
            "SELECT machine_id FROM spare_part_machines WHERE part_id = ?", (part_id,)
        ).fetchall()
        self.assertEqual([row["machine_id"] for row in assigned_ids], [self.machine])

    def test_editing_assigned_part_updates_location_on_every_machine(self):
        self.add_part(location="Półka A")
        part = self.part()
        target_id = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Tokarka', 'T1', 'S2')"
        ).lastrowid
        get_db().commit()
        self.client.post(f"/parts/{part['id']}/copy", data={"machine_id": target_id})

        response = self.client.post(f"/parts/{part['id']}/edit", data={
            "machine_id": target_id,
            "name": part["name"],
            "quantity": part["quantity"],
            "min_quantity": part["min_quantity"],
            "unit": part["unit"],
            "location": "Półka B",
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, f"/parts/machine/{target_id}")
        self.assertEqual(get_db().execute(
            "SELECT location FROM spare_parts WHERE id = ?", (part["id"],)
        ).fetchone()["location"], "Półka B")
        for machine_id in (self.machine, target_id):
            with self.subTest(machine_id=machine_id):
                page = self.client.get(f"/parts/machine/{machine_id}").get_data(as_text=True)
                self.assertIn('data-location="Półka B"', page)

    def test_part_copy_rejects_machine_already_assigned(self):
        self.add_part()
        part_id = self.part()["id"]
        target_id = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Tokarka', 'T1', 'S2')"
        ).lastrowid
        get_db().execute(
            "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)", (part_id, target_id)
        )
        get_db().commit()
        response = self.client.post(f"/parts/{part_id}/copy", data={"machine_id": target_id})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(get_db().execute("SELECT COUNT(*) FROM spare_parts").fetchone()[0], 1)

    def test_deleting_one_assigned_machine_preserves_shared_part(self):
        self.add_part()
        part_id = self.part()["id"]
        target_id = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Tokarka', 'T1', 'S2')"
        ).lastrowid
        get_db().execute(
            "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)", (part_id, target_id)
        )
        get_db().commit()
        with self.client.session_transaction() as session:
            session["role"] = "admin"

        self.client.post(f"/admin/machines/{self.machine}/delete")

        part = get_db().execute("SELECT * FROM spare_parts WHERE id = ?", (part_id,)).fetchone()
        self.assertIsNotNone(part)
        self.assertEqual(part["machine_id"], target_id)
        self.assertEqual(get_db().execute(
            "SELECT machine_id FROM spare_part_machines WHERE part_id = ?", (part_id,)
        ).fetchone()["machine_id"], target_id)

    def test_image_validation(self):
        for content, name in ((PNG, "a.svg"), (b"<script>", "a.png")):
            self.add_part(image=(io.BytesIO(content), name))
            self.assertIsNone(self.part())
        image = PNG
        self.add_part(image=(io.BytesIO(image), "../zdj.png"))
        self.assertTrue((Path(self.app.config["UPLOAD_DIR"]) / "parts" / self.part()["image"]).is_file())
        response = self.client.get(f"/parts/{self.part()['id']}/image")
        self.assertEqual(response.data, image)
        response.close()

    def test_multiple_part_images_are_preserved_listed_removed_and_exported(self):
        first_image = PNG
        second_image = PNG
        response = self.client.post(
            "/parts/new",
            data={
                "machine_id": str(self.machine),
                "name": "Czujnik",
                "quantity": "2",
                "min_quantity": "1",
                "images": [
                    (io.BytesIO(first_image), "pierwsze.png"),
                    (io.BytesIO(second_image), "drugie.png"),
                ],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        part = self.part()
        images = get_db().execute(
            "SELECT id, filename FROM spare_part_images WHERE part_id = ? ORDER BY id",
            (part["id"],),
        ).fetchall()
        self.assertEqual(len(images), 2)
        self.assertEqual(part["image"], images[0]["filename"])

        page = self.client.get(f"/parts/machine/{self.machine}").get_data(as_text=True)
        self.assertEqual(page.count("/image/"), 4)
        self.assertEqual(page.count('class="part-image-item u-display-none"'), 1)
        self.assertEqual(page.count('class="part-image-item"'), 1)
        catalog = self.client.get("/parts/list").get_data(as_text=True)
        self.assertEqual(catalog.count('class="part-image-item u-display-none"'), 1)
        self.assertEqual(catalog.count('class="part-image-item"'), 1)
        first_path = Path(self.app.config["UPLOAD_DIR"]) / "parts" / images[0]["filename"]
        second_path = Path(self.app.config["UPLOAD_DIR"]) / "parts" / images[1]["filename"]
        self.assertTrue(first_path.is_file())
        self.assertTrue(second_path.is_file())

        third_image = PNG
        response = self.client.post(
            f"/parts/{part['id']}/edit",
            data={
                "machine_id": str(self.machine),
                "name": "Czujnik",
                "quantity": "2",
                "min_quantity": "1",
                "remove_images": str(images[0]["id"]),
                "images": [(io.BytesIO(third_image), "trzecie.png")],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(first_path.exists())
        self.assertEqual(
            get_db().execute(
                "SELECT COUNT(*) FROM spare_part_images WHERE part_id = ?", (part["id"],)
            ).fetchone()[0],
            2,
        )

        with self.client.session_transaction() as session:
            session["logged_in"] = True
            session["role"] = "admin"
        exported = self.client.get("/admin/spare-parts/export")
        workbook = load_workbook(io.BytesIO(exported.data), data_only=True)
        self.assertEqual(workbook.sheetnames, ["CZĘŚCI ZAMIENNE"])
        sheet = workbook.active
        self.assertEqual(sheet.cell(row=1, column=13).value, "Zdjęcia części")
        self.assertEqual(
            sheet.cell(row=2, column=13).value,
            "; ".join(f"parts/{image['filename']}" for image in get_db().execute(
                "SELECT filename FROM spare_part_images WHERE part_id = ? ORDER BY id", (part["id"],)
            )),
        )
        imported = self.client.post(
            "/admin/spare-parts/import",
            data={"file": (io.BytesIO(exported.data), "czesci_zamienne.xlsx")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn("zaktualizowano: 1", imported.get_data(as_text=True))

    def test_part_files_are_saved_in_id_directory_downloaded_and_removed(self):
        response = self.client.post(
            "/parts/new",
            data={
                "machine_id": str(self.machine),
                "name": "Sterownik",
                "quantity": "1",
                "min_quantity": "0",
                "files": [
                    (io.BytesIO(b"%PDF-test"), "instrukcja.pdf"),
                    (io.BytesIO(b"kolumna;wartosc\nA;1"), "dane.txt"),
                    (io.BytesIO(b"excel bytes"), "tabela.xlsx"),
                ],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        part_id = self.part()["id"]
        attachments = get_db().execute(
            "SELECT id, filename, original_filename FROM spare_part_attachments "
            "WHERE part_id = ? ORDER BY id",
            (part_id,),
        ).fetchall()
        self.assertEqual(
            [item["original_filename"] for item in attachments],
            ["instrukcja.pdf", "dane.txt", "tabela.xlsx"],
        )
        for item in attachments:
            path = Path(self.app.config["UPLOAD_DIR"]) / "parts" / item["filename"]
            self.assertTrue(path.is_file())
            self.assertEqual(path.parent.name, str(part_id))

        edit_page = self.client.get(f"/parts/{part_id}/edit").get_data(as_text=True)
        self.assertIn("instrukcja.pdf", edit_page)
        downloaded = self.client.get(f"/parts/{part_id}/file/{attachments[0]['id']}")
        self.assertEqual(downloaded.data, b"%PDF-test")
        self.assertIn("attachment;", downloaded.headers["Content-Disposition"])
        self.assertEqual(downloaded.headers["X-Content-Type-Options"], "nosniff")
        downloaded.close()

        updated = self.client.post(
            f"/parts/{part_id}/edit",
            data={
                "machine_id": str(self.machine),
                "name": "Sterownik",
                "quantity": "1",
                "min_quantity": "0",
                "files": [(io.BytesIO(b"nowy opis"), "opis.txt")],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(updated.status_code, 302)
        self.assertEqual(
            get_db().execute(
                "SELECT COUNT(*) FROM spare_part_attachments WHERE part_id = ?", (part_id,)
            ).fetchone()[0],
            4,
        )

        deleted = self.client.delete(
            f"/api/parts/{part_id}/files/{attachments[0]['id']}"
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(
            (Path(self.app.config["UPLOAD_DIR"]) / "parts" / attachments[0]["filename"]).exists()
        )

    def test_existing_single_image_field_is_migrated(self):
        filename = "legacy.png"
        image_dir = Path(self.app.config["UPLOAD_DIR"]) / "parts"
        image_dir.mkdir(parents=True, exist_ok=True)
        (image_dir / filename).write_bytes(PNG)
        db = get_db()
        db.execute(
            """
            INSERT INTO spare_parts(machine_id, name, image, created_at, updated_at)
            VALUES (?, ?, ?, 'now', 'now')
            """,
            (self.machine, "Legacy", filename),
        )
        db.commit()

        init_db()

        part = get_db().execute(
            "SELECT id, image FROM spare_parts WHERE image LIKE '%legacy.png'"
        ).fetchone()
        row = get_db().execute(
            "SELECT filename FROM spare_part_images WHERE part_id = ?", (part["id"],)
        ).fetchone()
        self.assertIsNotNone(row)
        expected_filename = f"{part['id']}/{filename}"
        self.assertEqual(row["filename"], expected_filename)
        self.assertEqual(part["image"], expected_filename)
        self.assertFalse((image_dir / filename).exists())
        self.assertTrue((image_dir / expected_filename).is_file())
        self.assertEqual(get_db().execute(
            "SELECT machine_id FROM spare_part_machines WHERE part_id = ?", (part["id"],)
        ).fetchone()["machine_id"], self.machine)

    def test_legacy_images_move_into_part_folders_and_update_database_paths(self):
        self.add_part(name="Legacy")
        first_id = self.part()["id"]
        second_response = self.client.post(
            "/parts/new",
            data={
                "machine_id": self.machine,
                "name": "Legacy collision",
                "quantity": 1,
                "min_quantity": 0,
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(second_response.status_code, 302)
        second_id = get_db().execute(
            "SELECT id FROM spare_parts WHERE name = 'Legacy collision'"
        ).fetchone()["id"]

        image_dir = Path(self.app.config["UPLOAD_DIR"]) / "parts"
        image_dir.mkdir(parents=True, exist_ok=True)
        first_source = image_dir / "legacy.png"
        second_source = image_dir / "legacy-collision.png"
        first_source.write_bytes(PNG)
        second_source.write_bytes(b"source image")
        collision_target = image_dir / str(second_id) / second_source.name
        collision_target.parent.mkdir(parents=True, exist_ok=True)
        collision_target.write_bytes(b"existing file")

        db = get_db()
        db.executemany(
            "INSERT INTO spare_part_images(part_id, filename, created_at) VALUES (?, ?, 'now')",
            [(first_id, first_source.name), (second_id, second_source.name)],
        )
        db.executemany(
            "UPDATE spare_parts SET image = ? WHERE id = ?",
            [(first_source.name, first_id), (second_source.name, second_id)],
        )
        db.commit()

        self.assertEqual(migrate_legacy_image_directories(db, self.app.config["UPLOAD_DIR"]), 2)
        first = db.execute(
            "SELECT filename FROM spare_part_images WHERE part_id = ?", (first_id,)
        ).fetchone()["filename"]
        second = db.execute(
            "SELECT filename FROM spare_part_images WHERE part_id = ?", (second_id,)
        ).fetchone()["filename"]
        self.assertEqual(first, f"{first_id}/legacy.png")
        self.assertTrue(second.startswith(f"{second_id}/"))
        self.assertNotEqual(second, f"{second_id}/legacy-collision.png")
        self.assertFalse(first_source.exists())
        self.assertFalse(second_source.exists())
        self.assertEqual((image_dir / first).read_bytes(), PNG)
        self.assertEqual(collision_target.read_bytes(), b"existing file")
        self.assertEqual((image_dir / second).read_bytes(), b"source image")
        self.assertEqual(
            db.execute("SELECT image FROM spare_parts WHERE id = ?", (first_id,)).fetchone()["image"],
            first,
        )
        self.assertEqual(migrate_legacy_image_directories(db, self.app.config["UPLOAD_DIR"]), 0)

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

    def test_record_parts_include_catalog_sku(self):
        self.add_part(sku="LOZ-6204")
        record_id = self.create_record(2)

        used_parts = self.client.get(f"/api/record/{record_id}").json["used_parts"]

        self.assertEqual(used_parts[0]["sku"], "LOZ-6204")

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

    def test_parts_machine_search_matches_machine_part_name_sku_and_description(self):
        self.add_part(name="Czujnik temperatury", sku="TEMP-42",
                      notes="Pomiar wysokiej temperatury")
        other_machine = get_db().execute(
            "INSERT INTO machines(name, machine_type, serial_number) VALUES ('Tokarka', 'T1', 'S2')"
        ).lastrowid
        self.client.post("/parts/new", data={
            "machine_id": other_machine, "name": "Pasek napędowy", "quantity": 2,
            "min_quantity": 1, "sku": "BELT-7", "notes": "Przenosi napęd",
        })

        for search, expected_machine, unexpected_machine in (
            ("Prasa", "Prasa", "Tokarka"),
            ("temperatury", "Prasa", "Tokarka"),
            ("TEMP-42", "Prasa", "Tokarka"),
            ("wysokiej temperatury", "Prasa", "Tokarka"),
            ("BELT-7", "Tokarka", "Prasa"),
        ):
            with self.subTest(search=search):
                page = self.client.get("/parts", query_string={"q": search}).get_data(as_text=True)
                self.assertIn(expected_machine, page)
                self.assertNotIn(unexpected_machine, page)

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

    def test_spare_parts_import_export_round_trip_and_update(self):
        with self.client.session_transaction() as session:
            session["logged_in"] = True
            session["role"] = "admin"
        settings = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn("Import / export listy części zamiennych", settings)
        self.assertIn("/admin/spare-parts/import", settings)
        self.assertIn("/admin/spare-parts/export", settings)

        workbook = Workbook()
        sheet = workbook.active
        sheet.append([
            "Maszyna", "Typ maszyny", "Numer seryjny", "Nazwa części", "SKU / indeks",
            "Kategoria", "Ilość na stanie", "Ilość minimalna", "Jednostka",
            "Koszt jednostkowy [PLN]", "Lokalizacja", "Uwagi",
        ])
        sheet.append([
            "Prasa", "P1", "S1", "Łożysko 6204", "LOZ-6204", "Łożyska",
            12, 3, "szt.", 4.5, "Magazyn A", "Zapas krytyczny",
        ])
        sheet.append([
            "Nieznana", "P2", "S2", "Silnik", "SIL-1", None, 1, None,
            None, None, None, None,
        ])
        buffer = io.BytesIO()
        workbook.save(buffer)
        response = self.client.post(
            "/admin/spare-parts/import",
            data={"file": (io.BytesIO(buffer.getvalue()), "czesci.xlsx")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn("Dodano: 1, zaktualizowano: 0, pominięto: 1", response.get_data(as_text=True))
        part = self.part()
        self.assertEqual(
            (part["name"], part["sku"], part["quantity"], part["min_quantity"], part["unit_cost"]),
            ("Łożysko 6204", "LOZ-6204", 12, 3, 4.5),
        )

        exported = self.client.get("/admin/spare-parts/export")
        self.assertEqual(exported.status_code, 200)
        rows = list(load_workbook(io.BytesIO(exported.data), data_only=True).active.iter_rows(values_only=True))
        self.assertEqual(rows[0][0:4], ("Maszyna", "Typ maszyny", "Numer seryjny", "Nazwa części"))
        self.assertEqual(rows[1][3:7], ("Łożysko 6204", "LOZ-6204", "Łożyska", 12))

        update = Workbook()
        update.active.append(["Maszyna", "Typ maszyny", "Numer seryjny", "Nazwa części",
                              "SKU / indeks", "Ilość na stanie", "Uwagi"])
        update.active.append(["Prasa", "P1", "S1", "Łożysko 6204 2RS", "LOZ-6204", 9, None])
        update_buffer = io.BytesIO()
        update.save(update_buffer)
        response = self.client.post(
            "/admin/spare-parts/import",
            data={"file": (io.BytesIO(update_buffer.getvalue()), "aktualizacja.xlsx")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn("Dodano: 0, zaktualizowano: 1, pominięto: 0", response.get_data(as_text=True))
        updated = self.part()
        self.assertEqual((updated["name"], updated["quantity"], updated["category"], updated["notes"]),
                         ("Łożysko 6204 2RS", 9, "Łożyska", "Zapas krytyczny"))

    def test_spare_parts_import_links_images_from_copied_parts_directory(self):
        with self.client.session_transaction() as session:
            session["logged_in"] = True
            session["role"] = "admin"

        image_dir = Path(self.app.config["UPLOAD_DIR"]) / "parts"
        image_dir.mkdir(parents=True)
        filenames = ("bearing_front.png", "bearing_back.png")
        for filename in filenames:
            (image_dir / filename).write_bytes(PNG)

        workbook = Workbook()
        sheet = workbook.active
        sheet.append([
            "Maszyna", "Typ maszyny", "Numer seryjny", "Nazwa części",
            "Zdjęcia części",
        ])
        sheet.append([
            "Prasa", "P1", "S1", "Łożysko 6204",
            "; ".join(f"parts\\{filename}" for filename in filenames),
        ])
        buffer = io.BytesIO()
        workbook.save(buffer)
        response = self.client.post(
            "/admin/spare-parts/import",
            data={"file": (io.BytesIO(buffer.getvalue()), "czesci.xlsx")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )

        self.assertIn("Dodano: 1, zaktualizowano: 0, pominięto: 0", response.get_data(as_text=True))
        part = self.part()
        images = get_db().execute(
            "SELECT id, filename FROM spare_part_images WHERE part_id = ? ORDER BY id",
            (part["id"],),
        ).fetchall()
        self.assertEqual([image["filename"] for image in images], list(filenames))
        for image in images:
            fetched = self.client.get(f"/parts/{part['id']}/image/{image['id']}")
            self.assertEqual(fetched.status_code, 200)
            self.assertEqual(fetched.data, PNG)
            fetched.close()


if __name__ == "__main__":
    unittest.main()
