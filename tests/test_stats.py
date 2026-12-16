import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from app import create_app
from stats import (
    build_buckets,
    choose_grouping,
    compute_stats,
    failure_intervals,
    previous_range,
    resolve_range,
    normalize_factory_shifts,
    working_hours_between,
)

NOW = datetime(2026, 11, 14, 12, 0)


def record(record_id, machine_id, event_type, occurred, repaired=None, downtime=0.0, shifts=3, start_hour=7, **costs):
    # Domyślnie 3 zmiany (24 h/dobę): czas pracy = czas kalendarzowy, więc proste liczby w testach zostają czytelne.
    material = costs.get("material", 0.0)
    spare_parts = costs.get("spare_parts", 0.0)
    service = costs.get("service", 0.0)
    labor_pln = costs.get("labor_pln", 0.0)
    return {
        "id": record_id,
        "machine_id": machine_id,
        "machine_name": f"Maszyna {machine_id}",
        "machine_type": "Typ" if machine_id != 3 else "-",
        "serial_number": f"S{machine_id}",
        "event_type": event_type,
        "occurrence_at": occurred,
        "repaired_at": repaired,
        "downtime_hours": downtime,
        "shifts_per_day": shifts,
        "work_start_hour": start_hour,
        "material_cost": material,
        "spare_parts_cost": spare_parts,
        "service_cost": service,
        "total_cost": labor_pln + material + spare_parts + service,
    }


def planned(event_id, machine_id, planned_at, status="planned", event_type="Przegląd"):
    return {
        "id": event_id,
        "machine_id": machine_id,
        "machine_name": f"Maszyna {machine_id}",
        "machine_type": "Typ",
        "serial_number": f"S{machine_id}",
        "event_type": event_type,
        "description": "Przegląd roczny",
        "planned_at": planned_at,
        "status": status,
    }


def kpi(payload, key):
    return next(item for item in payload["kpis"] if item["key"] == key)


class StatsCalculationTests(unittest.TestCase):
    def sample_records(self):
        return [
            record(1, 1, "Awaria", datetime(2026, 11, 1, 8), datetime(2026, 11, 1, 10), 2.0, material=100, labor_pln=160),
            record(2, 1, "Awaria", datetime(2026, 11, 3, 10), datetime(2026, 11, 3, 11), 1.0, spare_parts=50),
            record(3, 1, "Awaria", datetime(2026, 11, 5, 15), None, 0.0),
            record(4, 2, "Przegląd", datetime(2026, 11, 4, 9), datetime(2026, 11, 4, 10), 1.0, service=300),
            record(5, 2, "Modernizacja", datetime(2026, 11, 6, 9)),
        ]

    def test_failure_intervals_use_end_of_previous_failure(self):
        intervals = failure_intervals(self.sample_records())

        self.assertEqual(sorted(round(hours, 2) for _, _, hours in intervals), [48.0, 52.0])
        self.assertTrue(all(machine_id == 1 for _, machine_id, _ in intervals))

    def with_window(self, shifts, start_hour=7):
        return [
            record(item["id"], item["machine_id"], item["event_type"], item["occurrence_at"],
                   item["repaired_at"], item["downtime_hours"], shifts=shifts, start_hour=start_hour)
            for item in self.sample_records()
        ]

    def test_mtbf_counts_only_working_window_of_machine(self):
        # Odstępy kalendarzowe 48 h i 52 h; okno pracy zaczyna się o 7:00.
        # 1 zmiana (7-15): 16 h i 20 h; 2 zmiany (7-23): 32 h i 36 h; 3 zmiany: całą dobę.
        for shifts, expected in ((1, 18.0), (2, 34.0), (3, 50.0)):
            payload = compute_stats(self.with_window(shifts), [], preset="4w", now=NOW)
            self.assertEqual(kpi(payload, "mtbf_h")["value"], expected)
            machine = next(row for row in payload["machines"] if row["machine_id"] == 1)
            self.assertEqual(machine["mtbf_h"], expected)
            self.assertEqual(machine["shifts_per_day"], shifts)

    def test_mtbf_depends_on_window_start_hour(self):
        payload = compute_stats(self.with_window(1, start_hour=6), [], preset="4w", now=NOW)
        self.assertEqual(kpi(payload, "mtbf_h")["value"], 17.5)  # 6-14: 16 h i 19 h
        self.assertEqual(payload["machines"][0]["work_start_hour"], 6)

    def test_missing_or_invalid_window_defaults_to_one_shift_from_seven(self):
        for value in (None, 0, 4, "x"):
            records = self.sample_records()
            for item in records:
                item["shifts_per_day"] = value
                item["work_start_hour"] = None
            payload = compute_stats(records, [], preset="4w", now=NOW)
            self.assertEqual(kpi(payload, "mtbf_h")["value"], 18.0)

    def test_working_hours_between_for_one_shift(self):
        start, end = datetime(2026, 10, 19, 13, 0), datetime(2026, 10, 20, 11, 36)
        self.assertEqual(round(working_hours_between(start, end, 7, 1), 2), 6.6)   # 7-15
        self.assertEqual(round(working_hours_between(start, end, 6, 1), 2), 6.6)   # 6-14
        self.assertEqual(round(working_hours_between(start, end, 6, 2), 2), 14.6)  # 6-22: 9 h + 5,6 h
        self.assertEqual(round(working_hours_between(start, end, 22, 1), 2), 8.0)  # 22-6 przez północ
        self.assertEqual(round(working_hours_between(start, end, 7, 3), 2), 22.6)  # cała doba

    def test_weekend_is_skipped_when_factory_is_off(self):
        friday, monday = datetime(2026, 10, 23, 14, 0), datetime(2026, 10, 26, 10, 0)
        self.assertEqual(working_hours_between(friday, monday, 7, 1, (3, 0, 0)), 4.0)   # 1 h pt + 3 h pn
        self.assertEqual(working_hours_between(friday, monday, 7, 1, (3, 1, 0)), 12.0)  # + sobota 7-15
        self.assertEqual(working_hours_between(friday, monday, 7, 1, (3, 1, 1)), 20.0)  # + niedziela 7-15
        self.assertEqual(working_hours_between(friday, monday, 7, 1), 20.0)             # brak ograniczeń fabryki

    def test_machine_never_works_more_shifts_than_factory_runs(self):
        friday, monday = datetime(2026, 10, 23, 14, 0), datetime(2026, 10, 26, 10, 0)
        # maszyna 3 zmiany, fabryka w sobotę 1 zmiana (7-15), niedziela wolna
        # pt 14:00 -> sob 7:00 (17 h, okno piątku) + sob 7-15 (8 h) + pn 7-10 (3 h)
        self.assertEqual(working_hours_between(friday, monday, 7, 3, (3, 1, 0)), 28.0)
        # maszyna 1 zmiana, fabryka 3 zmiany w niedzielę: maszyna zostaje przy swojej jednej
        self.assertEqual(working_hours_between(friday, monday, 7, 1, (3, 3, 3)), 20.0)

    def test_friday_night_shift_runs_into_saturday_morning(self):
        # 3 zmiany od 7:00 w pt: okno pt 7:00 - sob 7:00 należy do piątku; sobota wolna, wiec 17 h + 3 h w pn
        friday, monday = datetime(2026, 10, 23, 14, 0), datetime(2026, 10, 26, 10, 0)
        self.assertEqual(working_hours_between(friday, monday, 7, 3, (3, 0, 0)), 20.0)

    def test_normalize_factory_shifts(self):
        self.assertEqual(normalize_factory_shifts(None), (3, 3, 3))
        self.assertEqual(normalize_factory_shifts((2, 1, 0)), (2, 1, 0))
        self.assertEqual(normalize_factory_shifts((9, -1, 2)), (3, 0, 2))
        self.assertEqual(normalize_factory_shifts("x"), (3, 0, 0))

    def test_mtbf_skips_factory_days_off(self):
        # Awaria w piątek 14:00, naprawa 15:00; kolejna w poniedziałek 10:00 (fabryka pracuje pn-pt, 1 zmiana od 7:00).
        records = [
            record(1, 1, "Awaria", datetime(2026, 11, 6, 14), datetime(2026, 11, 6, 15), 1.0, shifts=1),
            record(2, 1, "Awaria", datetime(2026, 11, 9, 10), datetime(2026, 11, 9, 11), 1.0, shifts=1),
        ]
        for item in records:
            item["factory_shifts"] = (3, 0, 0)
        payload = compute_stats(records, [], preset="4w", now=NOW)
        self.assertEqual(kpi(payload, "mtbf_h")["value"], 3.0)  # tylko pn 7:00-10:00

    def test_failure_outside_working_hours_counts_from_next_shift(self):
        # Awaria po zmianie (15:00), naprawa następnego dnia o 10:00: licząc 6-14 tylko 4 h pracy.
        self.assertEqual(
            working_hours_between(datetime(2026, 11, 2, 15), datetime(2026, 11, 3, 10), 6, 1), 4.0
        )
        self.assertEqual(
            working_hours_between(datetime(2026, 11, 2, 15), datetime(2026, 11, 2, 20), 6, 1), 0.0
        )

    def test_kpis_for_current_period(self):
        payload = compute_stats(self.sample_records(), [], preset="4w", now=NOW)

        self.assertEqual(kpi(payload, "failures")["value"], 3)
        self.assertEqual(kpi(payload, "downtime_h")["value"], 3.0)
        self.assertEqual(kpi(payload, "mttr_h")["value"], 1.5)
        self.assertEqual(kpi(payload, "mttr_h")["n"], 2)
        self.assertEqual(kpi(payload, "mtbf_h")["value"], 50.0)
        self.assertEqual(kpi(payload, "mtbf_h")["n"], 2)
        self.assertEqual(kpi(payload, "cost_total")["value"], 610.0)
        self.assertAlmostEqual(kpi(payload, "cost_per_failure")["value"], 103.33, places=2)
        self.assertEqual(kpi(payload, "failure_share_pct")["value"], 60.0)
        self.assertEqual(payload["meta"]["record_count"], 5)

    def test_change_against_previous_period(self):
        records = self.sample_records() + [
            record(10, 1, "Awaria", datetime(2026, 10, 1, 8), datetime(2026, 10, 1, 9), 1.0),
            record(11, 1, "Awaria", datetime(2026, 10, 10, 8), datetime(2026, 10, 10, 9), 1.0),
        ]

        payload = compute_stats(records, [], preset="4w", now=NOW)

        failures = kpi(payload, "failures")
        self.assertEqual(failures["previous"], 2)
        self.assertEqual(failures["change_pct"], 50.0)
        self.assertEqual(payload["meta"]["previous_from"], "2026-09-20")
        self.assertEqual(payload["meta"]["previous_to"], "2026-10-17")

    def test_all_period_has_no_comparison(self):
        payload = compute_stats(self.sample_records(), [], preset="all", now=NOW)

        self.assertIsNone(payload["meta"]["previous_from"])
        self.assertTrue(all(item["previous"] is None and item["change_pct"] is None for item in payload["kpis"]))
        self.assertEqual(payload["meta"]["from"], "2026-11-01")

    def test_plan_compliance_and_overdue_list(self):
        scheduled = [
            planned(1, 1, datetime(2026, 11, 2, 8), status="done"),
            planned(2, 1, datetime(2026, 11, 3, 8)),
            planned(3, 2, datetime(2026, 11, 20, 8)),
            planned(4, 2, datetime(2026, 11, 1, 8), event_type="Własne"),
        ]

        payload = compute_stats(self.sample_records(), scheduled, preset="4w", now=NOW)

        compliance = kpi(payload, "plan_compliance_pct")
        self.assertEqual(compliance["value"], 50.0)
        self.assertEqual(compliance["n"], 2)
        self.assertEqual(payload["overdue"]["total"], 1)
        self.assertEqual(payload["overdue"]["items"][0]["days_overdue"], 11)
        self.assertEqual(payload["overdue"]["items"][0]["machine"], "Maszyna 1 · Typ")

    def test_overdue_events_ignore_selected_period(self):
        scheduled = [planned(1, 1, datetime(2025, 1, 10, 8))]

        payload = compute_stats(self.sample_records(), scheduled, preset="4w", now=NOW)

        self.assertEqual(payload["overdue"]["total"], 1)
        self.assertIsNone(kpi(payload, "plan_compliance_pct")["value"])

    def test_machine_costs_include_all_events_and_merge_the_tail(self):
        records = [
            record(number, number, "Przegląd", datetime(2026, 11, 1, 8), service=number * 10, labor_pln=5)
            for number in range(1, 13)
        ]

        items = compute_stats(records, [], preset="4w", now=NOW)["machine_costs"]

        self.assertEqual(len(items), 11)
        self.assertEqual(items[0]["cost"], {"labor": 5.0, "material": 0.0, "spare_parts": 0.0, "service": 120.0})
        self.assertIsNone(items[-1]["machine_id"])
        self.assertEqual(items[-1]["label"], "Pozostałe (2)")
        self.assertEqual(items[-1]["cost"]["service"], 30.0)

    def test_buckets_carry_mttr_and_mtbf(self):
        payload = compute_stats(self.sample_records(), [], preset="4w", now=NOW)

        buckets = payload["buckets"]
        self.assertEqual(sum(bucket["mttr_n"] for bucket in buckets), kpi(payload, "mttr_h")["n"])
        self.assertEqual(sum(bucket["mtbf_n"] for bucket in buckets), kpi(payload, "mtbf_h")["n"])

    def test_pareto_is_sorted_with_cumulative_share(self):
        records = [
            record(1, 1, "Awaria", datetime(2026, 11, 1, 8), datetime(2026, 11, 1, 14), 6.0),
            record(2, 2, "Awaria", datetime(2026, 11, 2, 8), datetime(2026, 11, 2, 11), 3.0),
            record(3, 3, "Awaria", datetime(2026, 11, 3, 8), datetime(2026, 11, 3, 9), 1.0),
        ]

        pareto = compute_stats(records, [], preset="4w", now=NOW)["pareto"]

        self.assertEqual(pareto["metric"], "downtime_h")
        self.assertEqual([item["value"] for item in pareto["items"]], [6.0, 3.0, 1.0])
        self.assertEqual([item["cum_pct"] for item in pareto["items"]], [60.0, 90.0, 100.0])
        self.assertEqual(pareto["items"][2]["label"], "Maszyna 3")

    def test_pareto_falls_back_to_failure_count_without_downtime(self):
        records = [
            record(1, 1, "Awaria", datetime(2026, 11, 1, 8)),
            record(2, 1, "Awaria", datetime(2026, 11, 2, 8)),
            record(3, 2, "Awaria", datetime(2026, 11, 3, 8)),
        ]

        pareto = compute_stats(records, [], preset="4w", now=NOW)["pareto"]

        self.assertEqual(pareto["metric"], "failures")
        self.assertEqual([item["value"] for item in pareto["items"]], [2, 1])

    def test_machine_rows_include_mttr_and_mtbf(self):
        payload = compute_stats(self.sample_records(), [], preset="4w", now=NOW)

        first = next(row for row in payload["machines"] if row["machine_id"] == 1)
        self.assertEqual(first["failures"], 3)
        self.assertEqual(first["mttr_h"], 1.5)
        self.assertEqual(first["mtbf_h"], 50.0)
        self.assertEqual(first["last_failure"], "2026-11-05T15:00")
        second = next(row for row in payload["machines"] if row["machine_id"] == 2)
        self.assertEqual(second["failures"], 0)
        self.assertIsNone(second["mtbf_h"])
        self.assertEqual(payload["machines"][0]["machine_id"], 1)

    def test_machine_filter_limits_every_section(self):
        scheduled = [planned(1, 1, datetime(2026, 11, 2, 8)), planned(2, 2, datetime(2026, 11, 2, 8))]

        payload = compute_stats(self.sample_records(), scheduled, preset="4w", machine_id=2, now=NOW)

        self.assertEqual(payload["meta"]["record_count"], 2)
        self.assertEqual(kpi(payload, "failures")["value"], 0)
        self.assertEqual({row["machine_id"] for row in payload["machines"]}, {2})
        self.assertEqual(payload["overdue"]["total"], 1)

    def test_buckets_hold_types_and_cost_breakdown(self):
        payload = compute_stats(
            self.sample_records(), [], preset="custom", date_from="2026-11-02", date_to="2026-11-15", now=NOW
        )

        self.assertEqual([bucket["label"] for bucket in payload["buckets"]], ["T45", "T46"])
        first, second = payload["buckets"]
        self.assertEqual(first["failures"], 2)
        self.assertEqual(first["types"]["Awaria"], 2)
        self.assertEqual(first["types"]["Przegląd"], 1)
        self.assertEqual(first["types"]["Modernizacja"], 1)
        self.assertEqual(first["cost"], {"labor": 0.0, "material": 0.0, "spare_parts": 50.0, "service": 300.0})
        self.assertEqual(second["failures"], 0)

    def test_labor_cost_is_remainder_of_total(self):
        payload = compute_stats(self.sample_records(), [], preset="4w", now=NOW)

        costs = payload["buckets"]
        self.assertEqual(sum(bucket["cost"]["labor"] for bucket in costs), 160.0)
        self.assertEqual(sum(bucket["cost"]["material"] for bucket in costs), 100.0)

    def test_unknown_event_type_counts_as_other(self):
        records = [record(1, 1, "Kalibracja", datetime(2026, 11, 3, 8))]

        payload = compute_stats(records, [], preset="4w", now=NOW)

        self.assertEqual(sum(bucket["types"]["Inne"] for bucket in payload["buckets"]), 1)

    def test_empty_data_does_not_fail(self):
        for preset in ("4w", "ytd", "all"):
            payload = compute_stats([], [], preset=preset, now=NOW)
            self.assertEqual(payload["meta"]["record_count"], 0)
            self.assertEqual(kpi(payload, "failures")["value"], 0)
            self.assertIsNone(kpi(payload, "mtbf_h")["value"])
            self.assertEqual(payload["pareto"]["items"], [])
            self.assertEqual(payload["machines"], [])
            self.assertTrue(payload["buckets"])

    def test_records_without_occurrence_date_are_skipped(self):
        records = self.sample_records() + [record(99, 1, "Awaria", None)]

        payload = compute_stats(records, [], preset="4w", now=NOW)

        self.assertEqual(payload["meta"]["record_count"], 5)


class StatsRangeTests(unittest.TestCase):
    def test_presets_cover_whole_weeks_ending_today(self):
        today = date(2026, 11, 14)

        preset, start, end = resolve_range("4w", None, None, today, None)

        self.assertEqual((preset, end), ("4w", today))
        self.assertEqual((end - start).days + 1, 28)

    def test_year_to_date_and_all(self):
        today = date(2026, 11, 14)

        self.assertEqual(resolve_range("ytd", None, None, today, None)[1], date(2026, 1, 1))
        self.assertEqual(resolve_range("all", None, None, today, date(2025, 3, 2))[1:], (date(2025, 3, 2), today))

    def test_invalid_custom_range_falls_back_to_default(self):
        preset, _, end = resolve_range("custom", "bzdura", "2026-11-01", date(2026, 11, 14), None)

        self.assertEqual(preset, "12w")
        self.assertEqual(end, date(2026, 11, 14))

    def test_reversed_custom_range_is_swapped(self):
        _, start, end = resolve_range("custom", "2026-11-10", "2026-11-01", date(2026, 11, 14), None)

        self.assertEqual((start, end), (date(2026, 11, 1), date(2026, 11, 10)))

    def test_unknown_preset_uses_default(self):
        self.assertEqual(resolve_range("xyz", None, None, date(2026, 11, 14), None)[0], "12w")

    def test_previous_range_has_same_length(self):
        self.assertEqual(previous_range(date(2026, 11, 1), date(2026, 11, 14)), (date(2026, 10, 18), date(2026, 10, 31)))

    def test_grouping_is_week_for_short_and_month_for_long_ranges(self):
        self.assertEqual(choose_grouping(date(2026, 8, 1), date(2026, 11, 14), None), "week")
        self.assertEqual(choose_grouping(date(2025, 11, 15), date(2026, 11, 14), None), "month")
        self.assertEqual(choose_grouping(date(2025, 11, 15), date(2026, 11, 14), "week"), "week")

    def test_month_buckets_and_labels(self):
        buckets = build_buckets(date(2026, 9, 15), date(2026, 11, 10), "month")

        self.assertEqual([bucket["label"] for bucket in buckets], ["wrz 2026", "paź 2026", "lis 2026"])
        self.assertEqual(buckets[0]["from"], date(2026, 9, 15))
        self.assertEqual(buckets[-1]["to"], date(2026, 11, 10))

    def test_week_labels_get_year_suffix_when_range_crosses_years(self):
        buckets = build_buckets(date(2026, 12, 20), date(2027, 1, 10), "week")

        self.assertEqual(buckets[0]["from"], date(2026, 12, 20))
        self.assertEqual([bucket["label"] for bucket in buckets], ["T51/26", "T52/26", "T53/26", "T01/27"])


class StatsRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temp_dir.name) / "test.sqlite3"),
                "UPLOAD_DIR": str(Path(self.temp_dir.name) / "uploads"),
                "SECRET_KEY": "test",
            }
        )
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["logged_in"] = True
            session["role"] = "admin"
            session["username"] = "admin"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_stats_are_restricted_to_admin(self):
        with self.client.session_transaction() as session:
            session["role"] = "user"
        self.assertEqual(self.client.get("/admin/statystyki").status_code, 302)
        self.assertEqual(self.client.get("/api/stats").status_code, 403)
        self.assertEqual(self.client.get("/statystyki").status_code, 404)

    def add_record(self, machine, event_type, occurred, repaired, labor="1", material="20"):
        response = self.client.post(
            "/",
            data={
                "occurrence_at": occurred,
                "repaired_at": repaired,
                "machine_name": machine,
                "machine_type": "Hydrauliczna",
                "serial_number": f"S-{machine}",
                "event_type": event_type,
                "description": "Test",
                "labor_cost": labor,
                "material_cost": material,
                "spare_parts_cost": "0",
                "service_cost": "0",
            },
        )
        self.assertIn(response.status_code, (200, 302))

    def test_stats_page_renders_filters_and_menu_link(self):
        self.add_record("Prasa 1", "Awaria", "2026-08-30T08:00", "2026-08-30T10:30")

        page = self.client.get("/admin/statystyki?preset=all").get_data(as_text=True)

        self.assertIn('id="stats-root"', page)
        self.assertIn("js/vendor/chart.umd.js", page)
        self.assertIn("js/stats.js", page)
        self.assertIn("Prasa 1", page)
        self.assertIn('<option value="all" selected>', page)
        self.assertIn(">Statystyki</a>", self.client.get("/").get_data(as_text=True))

    def test_stats_page_with_unknown_preset_selects_default(self):
        page = self.client.get("/admin/statystyki?preset=bzdura&machine_id=abc").get_data(as_text=True)

        self.assertIn('<option value="12w" selected>', page)

    def test_stats_pdf_is_generated_for_admin_only(self):
        pixel = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        data = {
            "info": ["Okres: <test> & ąę"],
            "kpis": [["Awarie", "2", "▲ +1%"]] * 8,
            "charts": [{"title": "Koszty", "image": pixel}] * 6,
            "table": [["Maszyna", "A", "B", "C", "D", "E", "F"]] + [["Prasa"] * 7] * 60,
            "note": "",
        }

        response = self.client.post("/api/stats/pdf", json=data)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data.startswith(b"%PDF"))
        self.assertEqual(self.client.post("/api/stats/pdf", json={}).status_code, 400)
        with self.client.session_transaction() as session:
            session["role"] = "user"
        self.assertEqual(self.client.post("/api/stats/pdf", json=data).status_code, 403)

    def test_stats_pdf_rejects_malformed_payload_without_traceback(self):
        malformed_payloads = (
            {},
            {"kpis": [], "charts": [], "table": []},
            {"kpis": "invalid", "charts": [], "table": [["Maszyna"]]},
            {"kpis": [], "charts": [{"title": "X", "image": "not-a-data-url"}], "table": [["Maszyna"]]},
        )
        for payload in malformed_payloads:
            with self.subTest(payload=payload):
                response = self.client.post("/api/stats/pdf", json=payload)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json, {"error": "Nieprawidłowe dane do raportu."})

    def test_stats_api_returns_aggregates(self):
        self.add_record("Prasa 1", "Awaria", "2026-08-30T08:00", "2026-08-30T10:30")
        self.add_record("Prasa 1", "Awaria", "2026-09-02T08:00", "2026-09-02T09:00")
        self.add_record("Prasa 2", "Przegląd", "2026-09-03T08:00", "2026-09-03T09:00")

        response = self.client.get("/api/stats?preset=all&group=month")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["meta"]["record_count"], 3)
        self.assertEqual(payload["meta"]["grouping"], "month")
        self.assertEqual({item["key"] for item in payload["kpis"]}, {
            "failures", "downtime_h", "mttr_h", "mtbf_h", "cost_total", "cost_per_failure",
            "failure_share_pct", "plan_compliance_pct",
        })
        failures = next(item for item in payload["kpis"] if item["key"] == "failures")
        self.assertEqual(failures["value"], 2)
        self.assertEqual(payload["pareto"]["items"][0]["name"], "Prasa 1")
        self.assertEqual([bucket["label"] for bucket in payload["buckets"]][:2], ["sie 2026", "wrz 2026"])

    def test_stats_api_filters_by_machine(self):
        self.add_record("Prasa 1", "Awaria", "2026-08-30T08:00", "2026-08-30T10:30")
        self.add_record("Prasa 2", "Awaria", "2026-09-03T08:00", "2026-09-03T09:00")
        with self.app.app_context():
            from app import get_db

            machine_id = int(get_db().execute("SELECT id FROM machines WHERE name = 'Prasa 2'").fetchone()["id"])

        payload = self.client.get(f"/api/stats?preset=all&machine_id={machine_id}").get_json()

        self.assertEqual(payload["meta"]["record_count"], 1)
        self.assertEqual(payload["meta"]["machine_id"], machine_id)
        self.assertEqual([row["name"] for row in payload["machines"]], ["Prasa 2"])

    def test_stats_api_ignores_invalid_parameters(self):
        response = self.client.get("/api/stats?preset=custom&from=x&to=y&machine_id=abc&group=day")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["meta"]["preset"], "12w")
        self.assertIsNone(payload["meta"]["machine_id"])
        self.assertEqual(payload["meta"]["record_count"], 0)


if __name__ == "__main__":
    unittest.main()
