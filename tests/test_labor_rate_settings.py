import tempfile
import unittest
from pathlib import Path

from app import create_app, get_db, get_labor_rate


class LaborRateSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "settings.sqlite3"
        self.uploads_path = Path(self.temp_dir.name) / "uploads"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(self.database_path),
                "UPLOAD_DIR": str(self.uploads_path),
                "SECRET_KEY": "test",
                "LABOR_RATE_PLN_PER_HOUR": 92.5,
            }
        )
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["role"] = "admin"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_labor_rate_can_be_saved_and_persists_over_config_default(self):
        page = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn('id="labor-rate"', page)
        self.assertIn('value="92.5"', page)

        response = self.client.post(
            "/admin/settings/labor-rate", data={"labor_rate": "125,5"}
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            saved_value = get_db().execute(
                "SELECT value FROM app_settings WHERE key = 'labor_rate_pln_per_hour'"
            ).fetchone()["value"]
            self.assertEqual(get_labor_rate(), 125.5)
        self.assertEqual(float(saved_value), 125.5)

        restarted_app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(self.database_path),
                "UPLOAD_DIR": str(self.uploads_path),
                "SECRET_KEY": "test",
                "LABOR_RATE_PLN_PER_HOUR": 92.5,
            }
        )
        with restarted_app.app_context():
            self.assertEqual(get_labor_rate(), 125.5)

    def test_invalid_labor_rates_are_rejected_without_overwriting_saved_value(self):
        self.client.post("/admin/settings/labor-rate", data={"labor_rate": "110"})
        for invalid_value in ("", "-1", "nan", "inf", "nie liczba"):
            with self.subTest(value=invalid_value):
                response = self.client.post(
                    "/admin/settings/labor-rate",
                    data={"labor_rate": invalid_value},
                    follow_redirects=True,
                )
                html = response.get_data(as_text=True)
                self.assertIn("alert-error", html)
                self.assertIn("robocizny", html.lower())
                with self.app.app_context():
                    self.assertEqual(get_labor_rate(), 110.0)


if __name__ == "__main__":
    unittest.main()
