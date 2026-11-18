import tempfile
import unittest
from pathlib import Path

from app import create_app


class HolidayTestBase(unittest.TestCase):
    def make_admin_client(self, **overrides):
        client = self.make_client(**overrides)
        with client.session_transaction() as session:
            session["logged_in"] = True
            session["role"] = "admin"
            session["username"] = "admin"
        return client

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



class CalendarHolidaysTests(HolidayTestBase):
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

    def test_custom_days_are_green_and_statutory_are_red(self):
        client = self.make_client(HOLIDAYS_EXTRA={"2026-11-20": "Dzień zakładowy"})
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertIn("calendar-day-holiday calendar-day-holiday-custom", html)
        self.assertEqual(html.count("calendar-day-holiday-custom"), 1)
        self.assertGreaterEqual(html.count("calendar-day-holiday"), 2)

    def test_custom_day_without_year_repeats_every_year(self):
        client = self.make_client(HOLIDAYS_EXTRA={"03-15": "Rocznica zakładu"})
        for year in (2026, 2027):
            html = client.get(f"/records-calendar?calendar_view=month&year={year}&month=3").get_data(as_text=True)
            self.assertIn("Rocznica zakładu", html)

    def test_custom_day_on_statutory_holiday_stays_red_with_both_names(self):
        client = self.make_client(HOLIDAYS_EXTRA={"2026-11-11": "Dzień firmowy"})
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertIn("Narodowe Święto Niepodległości / Dzień firmowy", html)
        self.assertNotIn("calendar-day-holiday-custom", html)

    def test_custom_days_work_without_country(self):
        client = self.make_client(HOLIDAYS_COUNTRY="", HOLIDAYS_EXTRA={"2026-11-20": "Dzień zakładowy"})
        html = client.get("/planowanie?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertIn("calendar-day-holiday-custom", html)
        self.assertNotIn("Niepodległości", html)

    def test_invalid_country_does_not_break_page(self):
        client = self.make_client(HOLIDAYS_COUNTRY="XX")
        response = client.get("/records-calendar?calendar_view=month&year=2026&month=11")
        self.assertEqual(response.status_code, 200)


class AdminCustomHolidaysTests(HolidayTestBase):
    """Własne dni wolne zarządzane w Ustawieniach (tabela custom_holidays)."""

    def test_admin_adds_holiday_shown_green_in_both_calendars(self):
        client = self.make_admin_client()
        response = client.post(
            "/admin/holidays",
            data={"holiday_date": "2026-11-20", "name": "Dzień zakładowy"},
            follow_redirects=True,
        )
        self.assertIn("Dzień wolny został dodany.", response.get_data(as_text=True))
        self.assertIn("Dzień zakładowy", response.get_data(as_text=True))
        for url in (
            "/records-calendar?calendar_view=month&year=2026&month=11",
            "/planowanie?calendar_view=month&year=2026&month=11",
        ):
            html = client.get(url).get_data(as_text=True)
            self.assertIn("calendar-day-holiday calendar-day-holiday-custom", html)
            self.assertIn("Dzień zakładowy", html)

    def test_recurring_holiday_repeats_every_year(self):
        client = self.make_admin_client()
        client.post("/admin/holidays", data={"holiday_date": "2026-03-15", "name": "Rocznica", "recurring": "on"})
        for year in (2026, 2027, 2030):
            html = client.get(f"/records-calendar?calendar_view=month&year={year}&month=3").get_data(as_text=True)
            self.assertIn("Rocznica", html)

    def test_one_off_holiday_does_not_repeat(self):
        client = self.make_admin_client()
        client.post("/admin/holidays", data={"holiday_date": "2026-03-15", "name": "Jednorazowy"})
        html = client.get("/records-calendar?calendar_view=month&year=2027&month=3").get_data(as_text=True)
        self.assertNotIn("Jednorazowy", html)

    def test_admin_deletes_holiday(self):
        client = self.make_admin_client()
        client.post("/admin/holidays", data={"holiday_date": "2026-11-20", "name": "Do usunięcia"})
        client.post("/admin/holidays/1/delete")
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertNotIn("Do usunięcia", html)

    def test_invalid_input_is_rejected(self):
        client = self.make_admin_client()
        bad_date = client.post("/admin/holidays", data={"holiday_date": "nie-data", "name": "X"}, follow_redirects=True)
        self.assertIn("Podaj poprawną datę", bad_date.get_data(as_text=True))
        no_name = client.post("/admin/holidays", data={"holiday_date": "2026-11-20", "name": "  "}, follow_redirects=True)
        self.assertIn("Podaj nazwę", no_name.get_data(as_text=True))

    def test_non_admin_cannot_add_or_delete(self):
        client = self.make_client()
        with client.session_transaction() as session:
            session["logged_in"] = True
            session["role"] = "user"
        client.post("/admin/holidays", data={"holiday_date": "2026-11-20", "name": "Hakerski"})
        admin = self.make_admin_client()
        html = admin.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertNotIn("Hakerski", html)


    def test_range_marks_every_day_inclusive(self):
        client = self.make_admin_client()
        client.post("/admin/holidays", data={"holiday_date": "2026-11-23", "end_date": "2026-11-25", "name": "Urlop zakładowy"})
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertEqual(html.count("calendar-day-holiday-custom"), 3)
        day = client.get("/records-calendar?calendar_view=day&calendar_date=2026-11-25").get_data(as_text=True)
        self.assertIn("Urlop zakładowy", day)
        after = client.get("/records-calendar?calendar_view=day&calendar_date=2026-11-26").get_data(as_text=True)
        self.assertNotIn("Urlop zakładowy", after)

    def test_empty_or_equal_end_date_means_single_day(self):
        client = self.make_admin_client()
        client.post("/admin/holidays", data={"holiday_date": "2026-11-20", "end_date": "", "name": "Jeden"})
        client.post("/admin/holidays", data={"holiday_date": "2026-11-27", "end_date": "2026-11-27", "name": "Drugi"})
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertEqual(html.count("calendar-day-holiday-custom"), 2)

    def test_range_crossing_year_end_in_both_calendars(self):
        client = self.make_admin_client()
        client.post("/admin/holidays", data={"holiday_date": "2026-12-28", "end_date": "2027-01-03", "name": "Przerwa świąteczna"})
        for url in (
            "/records-calendar?calendar_view=month&year=2027&month=1",
            "/planowanie?calendar_view=month&year=2027&month=1",
        ):
            html = client.get(url).get_data(as_text=True)
            self.assertIn("Przerwa świąteczna", html)

    def test_recurring_range_crossing_year_end_repeats(self):
        client = self.make_admin_client()
        client.post("/admin/holidays", data={"holiday_date": "2026-12-28", "end_date": "2027-01-03", "name": "Przerwa", "recurring": "on"})
        html = client.get("/records-calendar?calendar_view=month&year=2028&month=1").get_data(as_text=True)
        self.assertIn("Przerwa", html)
        self.assertIn("calendar-day-holiday-custom", html)

    def test_invalid_ranges_are_rejected(self):
        client = self.make_admin_client()
        before = client.post("/admin/holidays", data={"holiday_date": "2026-11-25", "end_date": "2026-11-20", "name": "X"}, follow_redirects=True)
        self.assertIn("nie może być wcześniejsza", before.get_data(as_text=True))
        bad = client.post("/admin/holidays", data={"holiday_date": "2026-11-25", "end_date": "zle", "name": "X"}, follow_redirects=True)
        self.assertIn("poprawną datę końcową", bad.get_data(as_text=True))
        long = client.post("/admin/holidays", data={"holiday_date": "2026-01-01", "end_date": "2027-12-31", "name": "X"}, follow_redirects=True)
        self.assertIn("maksymalnie 366", long.get_data(as_text=True))
        html = client.get("/admin/settings").get_data(as_text=True)
        self.assertIn("Brak oznaczonych dni.", html)

    def test_holidays_are_on_settings_page_only(self):
        client = self.make_admin_client()
        settings_html = client.get("/admin/settings").get_data(as_text=True)
        users_html = client.get("/admin/users").get_data(as_text=True)
        self.assertIn("Oznaczenia dni w kalendarzu", settings_html)
        self.assertIn("Import, eksport i oznaczenia dni", settings_html)
        self.assertIn('card-title">Oznaczenia dni w kalendarzu <small class="u-text-transform-none">', settings_html)
        self.assertIn("Dodaj ważny dzień lub zakres", settings_html)
        self.assertIn("Dodaj oznaczenie", settings_html)
        self.assertNotIn("Oznaczenia dni w kalendarzu", users_html)

    def test_old_settings_url_redirects_to_new_url(self):
        client = self.make_admin_client()
        response = client.get("/admin/data")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers["Location"], "/admin/settings")

    def test_admin_list_shows_range(self):
        client = self.make_admin_client()
        html = client.post(
            "/admin/holidays",
            data={"holiday_date": "2026-11-23", "end_date": "2026-11-25", "name": "Urlop"},
            follow_redirects=True,
        ).get_data(as_text=True)
        self.assertIn("23.11.2026 – 25.11.2026", html)

    def test_existing_database_without_end_date_column_is_migrated(self):
        import sqlite3

        db_path = str(Path(self.temp_dir.name) / "old.sqlite3")
        connection = sqlite3.connect(db_path)
        connection.execute(
            "CREATE TABLE custom_holidays (id INTEGER PRIMARY KEY AUTOINCREMENT, holiday_date TEXT NOT NULL,"
            " name TEXT NOT NULL, recurring INTEGER NOT NULL DEFAULT 0, created_by_user_id INTEGER, created_at TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO custom_holidays(holiday_date, name, recurring, created_at) VALUES ('2026-11-20', 'Stary wpis', 0, 'x')"
        )
        connection.commit()
        connection.close()
        client = self.make_admin_client(DATABASE=db_path)
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertIn("Stary wpis", html)
        client.post("/admin/holidays", data={"holiday_date": "2026-11-23", "end_date": "2026-11-24", "name": "Nowy zakres"})
        html = client.get("/records-calendar?calendar_view=month&year=2026&month=11").get_data(as_text=True)
        self.assertIn("Nowy zakres", html)


if __name__ == "__main__":
    unittest.main()
