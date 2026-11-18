import tempfile
import unittest
from pathlib import Path

from app import create_app


class CalendarHolidaysTests(unittest.TestCase):
    def make_client(self, **overrides):
        config = {
            "TESTING": True,
            "REQUIRE_LOGIN": False,
            "DATABASE": str(Path(self.temp_dir.name) / "t.sqlite3"),
            "UPLOAD_DIR": str(Path(self.temp_dir.name) / "uploads"),
            "SECRET_KEY": "test",
        }
        config.update(overrides)
        return create_app(config).test_client()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_default_poland_month_view_marks_holiday(self):
        client = self.make_client()
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertIn("calendar-day-holiday", html)
        self.assertIn("Narodowe Święto Niepodległości", html)

    def test_planning_calendar_marks_holiday(self):
        client = self.make_client()
        html = client.get("/planowanie?calendar_view=month&year=2026&month=12").get_data(as_text=True)
        self.assertIn("calendar-day-holiday", html)
        self.assertIn("Boże Narodzenie", html)

    def test_week_and_day_views(self):
        client = self.make_client()
        week = client.get("/records-calendar?calendar_view=week&iso_week=2026-W46").get_data(as_text=True)
        self.assertIn("calendar-day-holiday", week)
        day = client.get("/records-calendar?calendar_view=day&calendar_date=2026-11-11").get_data(as_text=True)
        self.assertIn("calendar-holiday-banner", day)

    def test_year_view_has_holiday_without_label(self):
        client = self.make_client()
        html = client.get("/records-calendar?calendar_view=year&year=2026").get_data(as_text=True)
        self.assertIn("calendar-day-holiday", html)
        self.assertNotIn("calendar-holiday-label", html)

    def test_country_is_configurable(self):
        client = self.make_client(HOLIDAYS_COUNTRY="DE", HOLIDAYS_LANGUAGE="de")
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=10").get_data(as_text=True)
        self.assertIn("Tag der Deutschen Einheit", html)
        self.assertNotIn("Niepodległości", html)

    def test_extra_days_and_disable_switch(self):
        client = self.make_client(HOLIDAYS_EXTRA={"2026-11-20": "Dzień zakładowy"})
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertIn("Dzień zakładowy", html)
        off = self.make_client(HOLIDAYS_ENABLED=False)
        html = off.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertNotIn("calendar-day-holiday", html)

    def test_invalid_country_does_not_break_page(self):
        client = self.make_client(HOLIDAYS_COUNTRY="XX")
        response = client.get("/records-calendar?calendar_view=month&year=2026&month=11")
        self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
