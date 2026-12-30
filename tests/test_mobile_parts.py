import io
import unittest

from openpyxl import load_workbook

from tests import test_spare_parts as base
from app import get_db


class MobilePartsTests(unittest.TestCase):
    setUp, tearDown, part = (base.SparePartsTests.setUp, base.SparePartsTests.tearDown,
                             base.SparePartsTests.part)

    def item(self, **extra):
        return {"machine_id": self.machine, "name": "Pas", "quantity": "2,5", "min_quantity": "1",
                "client_id": "a", **extra}

    def send(self, data):
        return self.client.post("/mobile/api/parts", data=data, headers={"X-PWA": "1"})

    def test_add_with_photo_is_idempotent(self):
        for _ in range(2):
            self.assertEqual(self.send(self.item(photo=(io.BytesIO(base.PNG), "f.png"))).status_code, 200)
        self.assertEqual(get_db().execute("SELECT COUNT(*) FROM spare_parts").fetchone()[0], 1)
        self.assertEqual(self.part()["quantity"], 2.5)
        self.assertTrue(self.part()["image"])
        self.assertEqual(self.send(self.item(client_id="b")).status_code, 400)

    def test_export_and_assets(self):
        response = self.client.post("/mobile/api/export", json=[self.item(name="=1+1")])
        cell = load_workbook(io.BytesIO(response.data)).active["D2"]
        self.assertEqual((cell.value, cell.data_type), ("=1+1", "s"))
        for url in ("/mobile/parts", "/mobile/sw.js", "/mobile/manifest.webmanifest", "/mobile/api/machines"):
            with self.client.get(url) as page:
                self.assertEqual(page.status_code, 200)

    def test_photo_input_supports_gallery_and_camera(self):
        page = self.client.get("/mobile/parts").get_data(as_text=True)
        self.assertIn('id="photo" type="file" accept="image/*"', page)
        self.assertIn('id="photo-camera" type="file" accept="image/*" capture="environment"', page)

    def test_mobile_parts_page_has_clear_photo_actions_and_export_heading(self):
        page = self.client.get("/mobile/parts").get_data(as_text=True)
        back_button = '<a class="back-button" href="/parts">← Wróć do CMMS</a>'
        self.assertIn(back_button, page)
        self.assertGreater(page.index(back_button), page.index('<button id="xlsx">'))
        self.assertIn("width: 100%;", page)
        self.assertIn("font-size: clamp(1.5rem, 6vw, 1.8rem)", page)
        self.assertIn('<strong>Skanuj naklejkę lub kod</strong>', page)
        self.assertIn("Zrób zdjęcie etykiety albo wybierz obraz z urządzenia.", page)
        self.assertLess(page.index('id="photo-camera"'), page.index('id="photo"'))
        self.assertIn('<h2 id="export-heading">Eksport</h2>', page)

    def test_category_input_offers_standard_category_suggestions(self):
        page = self.client.get("/mobile/parts").get_data(as_text=True)
        self.assertIn('name="category" list="part-categories"', page)
        for category in ("elektryka", "mechanika", "pneumatyka", "hydraulika", "eksploatacyjne"):
            self.assertIn(f'<option value="{category}">', page)
