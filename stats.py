"""Aggregations for the maintenance statistics panel.

The module is intentionally independent from Flask and SQLite: it receives plain
dictionaries (already parsed dates) and returns JSON-serialisable data, so every
metric can be unit tested without a database.

Definitions used by the panel
-----------------------------
* Failure      - a record whose ``event_type`` is ``Awaria``.
* Downtime     - ``downtime_hours`` of failures (open failures count as 0 h): the whole
                 time between occurrence and repair, including waiting for parts/decisions.
* MTTR         - mean exclusion time of *closed* failures (those with ``repaired_at``).
                 It uses ``downtime_hours`` (including any manual adjustment).
* MTBF         - mean *operating* time between the end of one failure and the start of
                 the next failure of the same machine (intervals ending in the period).
                 Only the part of the interval inside the machine's daily working window
                 counts: it starts at ``work_start_hour`` and lasts ``shifts_per_day`` x 8 h
                 (default 1 shift from 07:00), but only on the factory's working days and
                 for at most the number of shifts the factory runs that day
                 (``factory_shifts`` = Mon-Fri, Saturday, Sunday; 0 = day off).
                 Public holidays are not subtracted.
* Plan         - planned events (``Własne`` excluded): done / (done + overdue).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any, Iterable

FAILURE_TYPE = "Awaria"
EVENT_TYPE_ORDER = ("Awaria", "Przegląd", "Modernizacja", "Interwencja", "Inne")
PRESET_WEEKS = {"4w": 4, "12w": 12, "26w": 26, "52w": 52}
PRESETS = (*PRESET_WEEKS, "ytd", "all", "custom")
DEFAULT_PRESET = "12w"
SHIFT_HOURS = 8
DEFAULT_SHIFTS = 1
DEFAULT_WORK_START_HOUR = 7
DEFAULT_FACTORY_SHIFTS = (3, 0, 0)  # pon-pt do 3 zmian, sobota i niedziela wolne
NO_FACTORY_LIMIT = (3, 3, 3)
MAX_SHIFTS = 3
PARETO_LIMIT = 10
OVERDUE_LIMIT = 8
MACHINE_COST_LIMIT = 10
COST_KEYS = ("labor", "material", "spare_parts", "service")
MONTH_ABBREVIATIONS = ("sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru")

# key, Polish label, unit, which direction is an improvement
KPI_DEFINITIONS = (
    ("failures", "Awarie", "count", "lower"),
    ("downtime_h", "Przestoje awaryjne", "hours", "lower"),
    ("mttr_h", "MTTR – średni czas naprawy", "hours", "lower"),
    ("mtbf_h", "MTBF – średni czas między awariami", "duration", "higher"),
    ("cost_total", "Koszty łącznie", "pln", "lower"),
    ("cost_per_failure", "Koszt jednej awarii", "pln", "lower"),
    ("failure_share_pct", "Udział awarii w zdarzeniach", "percent", "lower"),
    ("plan_compliance_pct", "Realizacja planu", "percent", "higher"),
)


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def cost_breakdown(item: dict[str, Any]) -> dict[str, float]:
    """Cost components of a record; labor is what remains of the net total."""
    parts = {key: _number(item[f"{key}_cost"]) for key in COST_KEYS[1:]}
    return {"labor": max(0.0, _number(item["total_cost"]) - sum(parts.values())), **parts}


def machine_cost_items(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Costs per machine (all event types), most expensive first; the tail is merged into one row."""
    by_machine: dict[int, dict[str, Any]] = {}
    for item in records:
        row = by_machine.setdefault(item["machine_id"], {
            "machine_id": item["machine_id"],
            "label": machine_label(item["machine_name"], item["machine_type"]),
            "name": item["machine_name"],
            "machine_type": item["machine_type"],
            "serial_number": item["serial_number"],
            "cost": dict.fromkeys(COST_KEYS, 0.0),
        })
        for key, value in cost_breakdown(item).items():
            row["cost"][key] += value
    rows = sorted(
        (row for row in by_machine.values() if sum(row["cost"].values()) > 0),
        key=lambda row: (-sum(row["cost"].values()), row["label"].lower()),
    )
    rest = rows[MACHINE_COST_LIMIT:]
    rows = rows[:MACHINE_COST_LIMIT]
    if rest:
        rows.append({
            "machine_id": None,
            "label": f"Pozostałe ({len(rest)})",
            "cost": {key: sum(row["cost"][key] for row in rest) for key in COST_KEYS},
        })
    for row in rows:
        row["cost"] = {key: _round(value) for key, value in row["cost"].items()}
    return rows


def normalize_shifts(value: Any) -> int:
    """Number of shifts per day (1..3); missing or invalid values mean the default of one shift."""
    try:
        shifts = int(value)
    except (TypeError, ValueError):
        return DEFAULT_SHIFTS
    return shifts if 1 <= shifts <= MAX_SHIFTS else DEFAULT_SHIFTS


def normalize_start_hour(value: Any) -> int:
    """Hour (0..23) at which the machine's working window starts; invalid values mean 07:00."""
    try:
        hour = int(value)
    except (TypeError, ValueError):
        return DEFAULT_WORK_START_HOUR
    return hour if 0 <= hour <= 23 else DEFAULT_WORK_START_HOUR


def normalize_factory_shifts(value: Any) -> tuple[int, int, int]:
    """Shifts the factory runs on Mon-Fri, Saturday and Sunday (0..3 each); no value means no limit."""
    if value is None:
        return NO_FACTORY_LIMIT
    try:
        weekdays, saturday, sunday = (int(item) for item in value)
    except (TypeError, ValueError):
        return DEFAULT_FACTORY_SHIFTS
    clamp = lambda item: max(0, min(MAX_SHIFTS, item))  # noqa: E731
    return clamp(weekdays), clamp(saturday), clamp(sunday)


def working_hours_between(
    start: datetime,
    end: datetime,
    start_hour: Any = None,
    shifts: Any = None,
    factory_shifts: Any = None,
) -> float:
    """Hours of ``start..end`` that fall inside the machine's working time.

    On every day the window begins at ``start_hour`` and lasts ``shifts`` x 8 h (so it may run past
    midnight, e.g. one shift from 22:00 works until 06:00). The machine works at most as many shifts
    as the factory runs that weekday: ``factory_shifts`` is ``(Mon-Fri, Saturday, Sunday)`` and
    ``0`` means the day is off. A window belongs to the day it starts on. Without
    ``factory_shifts`` the factory is assumed to work every day.
    """
    if end <= start:
        return 0.0
    machine_shifts = normalize_shifts(shifts)
    caps = normalize_factory_shifts(factory_shifts)
    hour = normalize_start_hour(start_hour)
    total = 0.0
    day = start.date() - timedelta(days=1)  # a window that began the day before may still be running
    while day <= end.date():
        day_shifts = min(machine_shifts, caps[max(0, day.weekday() - 4)])
        if day_shifts:
            window_start = datetime.combine(day, time(hour))
            low = max(window_start, start)
            high = min(window_start + timedelta(hours=day_shifts * SHIFT_HOURS), end)
            if high > low:
                total += (high - low).total_seconds()
        day += timedelta(days=1)
    return total / 3600


def _parse_iso_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def machine_label(name: Any, machine_type: Any) -> str:
    name_text = str(name or "").strip()
    type_text = str(machine_type or "").strip()
    if type_text and type_text != "-":
        return f"{name_text} · {type_text}"
    return name_text


# --------------------------------------------------------------------------- range


def resolve_range(
    preset: str | None,
    date_from: Any,
    date_to: Any,
    today: date,
    earliest: date | None,
) -> tuple[str, date, date]:
    """Return ``(preset, start, end)`` for the requested period; invalid input falls back to the default."""
    preset = preset if preset in PRESETS else DEFAULT_PRESET
    if preset == "custom":
        start, end = _parse_iso_date(date_from), _parse_iso_date(date_to)
        if start is None or end is None:
            preset = DEFAULT_PRESET
        else:
            if start > end:
                start, end = end, start
            return preset, start, end
    if preset in PRESET_WEEKS:
        return preset, today - timedelta(days=7 * PRESET_WEEKS[preset] - 1), today
    if preset == "ytd":
        return preset, date(today.year, 1, 1), today
    return "all", min(earliest or today, today), today


def previous_range(start: date, end: date) -> tuple[date, date]:
    """The period of the same length directly before ``start``."""
    length = (end - start).days + 1
    previous_end = start - timedelta(days=1)
    return previous_end - timedelta(days=length - 1), previous_end


def choose_grouping(start: date, end: date, requested: str | None) -> str:
    if requested in {"week", "month"}:
        return requested
    return "week" if (end - start).days <= 190 else "month"


def build_buckets(start: date, end: date, grouping: str) -> list[dict[str, Any]]:
    """Consecutive calendar weeks (Monday start) or months covering ``start..end``."""
    buckets: list[dict[str, Any]] = []
    if grouping == "month":
        cursor = date(start.year, start.month, 1)
        while cursor <= end:
            following = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
            buckets.append({
                "key": (cursor.year, cursor.month),
                "label": f"{MONTH_ABBREVIATIONS[cursor.month - 1]} {cursor.year}",
                "from": max(cursor, start),
                "to": min(following - timedelta(days=1), end),
            })
            cursor = following
        return buckets

    cursor = start - timedelta(days=start.weekday())
    while cursor <= end:
        iso_year, iso_week, _ = cursor.isocalendar()
        buckets.append({
            "key": (iso_year, iso_week),
            "label": f"T{iso_week:02d}",
            "iso_year": iso_year,
            "from": max(cursor, start),
            "to": min(cursor + timedelta(days=6), end),
        })
        cursor += timedelta(days=7)
    if len({bucket["iso_year"] for bucket in buckets}) > 1:
        for bucket in buckets:
            bucket["label"] += f"/{bucket['iso_year'] % 100:02d}"
    return buckets


def bucket_key(moment: date, grouping: str) -> tuple[int, int]:
    if grouping == "month":
        return (moment.year, moment.month)
    iso_year, iso_week, _ = moment.isocalendar()
    return (iso_year, iso_week)


# --------------------------------------------------------------------------- KPI


def failure_intervals(records: Iterable[dict[str, Any]]) -> list[tuple[date, int, float]]:
    """Uptime intervals ``(next_failure_date, machine_id, hours)`` between consecutive failures per machine.

    ``hours`` are operating hours: the part of the calendar gap inside the machine's working window.
    """
    by_machine: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if record["event_type"] == FAILURE_TYPE and record.get("occurrence_at"):
            by_machine[record["machine_id"]].append(record)
    intervals: list[tuple[date, int, float]] = []
    for machine_id, failures in by_machine.items():
        failures.sort(key=lambda item: item["occurrence_at"])
        for previous, current in zip(failures, failures[1:]):
            previous_end = previous.get("repaired_at")
            if not previous_end or previous_end < previous["occurrence_at"]:
                previous_end = previous["occurrence_at"]
            hours = working_hours_between(
                previous_end, current["occurrence_at"],
                current.get("work_start_hour"), current.get("shifts_per_day"),
                current.get("factory_shifts"),
            )
            intervals.append((current["occurrence_at"].date(), machine_id, hours))
    return intervals


def _plan_counts(scheduled: list[dict[str, Any]], start: date, end: date, now: datetime) -> tuple[int, int]:
    done = overdue = 0
    for event in scheduled:
        if not start <= event["planned_at"].date() <= end:
            continue
        if event["status"] == "done":
            done += 1
        elif event["planned_at"] < now:
            overdue += 1
    return done, overdue


def period_metrics(
    records: list[dict[str, Any]],
    intervals: list[tuple[date, int, float]],
    scheduled: list[dict[str, Any]],
    start: date,
    end: date,
    now: datetime,
) -> dict[str, Any]:
    in_range = [item for item in records if start <= item["occurrence_at"].date() <= end]
    failures = [item for item in in_range if item["event_type"] == FAILURE_TYPE]
    closed = [item for item in failures if item.get("repaired_at")]
    period_intervals = [hours for moment, _, hours in intervals if start <= moment <= end]
    done, overdue = _plan_counts(scheduled, start, end, now)
    failure_cost = sum(_number(item["total_cost"]) for item in failures)
    return {
        "failures": float(len(failures)),
        "downtime_h": sum(_number(item["downtime_hours"]) for item in failures),
        "mttr_h": _mean([_number(item["downtime_hours"]) for item in closed]),
        "mttr_n": len(closed),
        "mtbf_h": _mean(period_intervals),
        "mtbf_n": len(period_intervals),
        "cost_total": sum(_number(item["total_cost"]) for item in in_range),
        "cost_per_failure": failure_cost / len(failures) if failures else None,
        "failure_share_pct": len(failures) / len(in_range) * 100 if in_range else None,
        "plan_compliance_pct": done / (done + overdue) * 100 if done + overdue else None,
        "plan_n": done + overdue,
        "record_count": len(in_range),
    }


def build_kpis(current: dict[str, Any], previous: dict[str, Any] | None) -> list[dict[str, Any]]:
    sample_sizes = {"mttr_h": "mttr_n", "mtbf_h": "mtbf_n", "plan_compliance_pct": "plan_n"}
    kpis = []
    for key, label, unit, better in KPI_DEFINITIONS:
        value = current[key]
        previous_value = previous[key] if previous else None
        change = None
        if value is not None and previous_value not in (None, 0):
            change = (value - previous_value) / previous_value * 100
        item: dict[str, Any] = {
            "key": key,
            "label": label,
            "unit": unit,
            "better": better,
            "value": _round(value),
            "previous": _round(previous_value),
            "change_pct": _round(change, 1),
        }
        if key in sample_sizes:
            item["n"] = current[sample_sizes[key]]
        kpis.append(item)
    return kpis


# --------------------------------------------------------------------------- main entry


def compute_stats(
    records: list[dict[str, Any]],
    scheduled: list[dict[str, Any]],
    *,
    preset: str | None = None,
    date_from: Any = None,
    date_to: Any = None,
    grouping: str | None = None,
    machine_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the whole payload of the statistics panel.

    ``records``: dicts with machine_id, machine_name, machine_type, serial_number, event_type,
    occurrence_at, repaired_at (datetime | None), shifts_per_day (1-3, default 1), work_start_hour (0-23, default 7) and factory_shifts
    ((Mon-Fri, Sat, Sun) shifts run by the factory; missing = no limit) (working time for MTBF),
    downtime_hours (used for downtime and MTTR)
    and the four cost columns + total_cost.
    ``scheduled``: dicts with machine_id, machine_name, machine_type, event_type, description,
    planned_at (datetime) and status (``planned`` / ``done``).
    """
    now = now or datetime.now()
    today = now.date()
    records = [item for item in records if item.get("occurrence_at")]
    scheduled = [item for item in scheduled if item.get("planned_at") and item["event_type"] != "Własne"]
    if machine_id is not None:
        records = [item for item in records if item["machine_id"] == machine_id]
        scheduled = [item for item in scheduled if item["machine_id"] == machine_id]

    all_dates = [item["occurrence_at"].date() for item in records]
    all_dates += [item["planned_at"].date() for item in scheduled]
    preset, start, end = resolve_range(preset, date_from, date_to, today, min(all_dates) if all_dates else None)
    grouping = choose_grouping(start, end, grouping)
    previous = previous_range(start, end) if preset != "all" else None

    intervals = failure_intervals(records)
    current_metrics = period_metrics(records, intervals, scheduled, start, end, now)
    previous_metrics = period_metrics(records, intervals, scheduled, *previous, now) if previous else None

    in_range = [item for item in records if start <= item["occurrence_at"].date() <= end]

    # --- buckets (trend, costs, event types) ---
    buckets = build_buckets(start, end, grouping)
    bucket_index = {bucket["key"]: index for index, bucket in enumerate(buckets)}
    for bucket in buckets:
        bucket.update(
            failures=0, downtime_h=0.0,
            types={name: 0 for name in EVENT_TYPE_ORDER},
            cost=dict.fromkeys(COST_KEYS, 0.0),
        )
    for item in in_range:
        bucket = buckets[bucket_index[bucket_key(item["occurrence_at"].date(), grouping)]]
        event_type = item["event_type"] if item["event_type"] in EVENT_TYPE_ORDER else "Inne"
        bucket["types"][event_type] += 1
        if item["event_type"] == FAILURE_TYPE:
            bucket["failures"] += 1
            bucket["downtime_h"] += _number(item["downtime_hours"])
        for key, value in cost_breakdown(item).items():
            bucket["cost"][key] += value
    bucket_payload = []
    for bucket in buckets:
        # MTTR i MTBF w przedziale: te same definicje co w KPI.
        metrics = period_metrics(records, intervals, scheduled, bucket["from"], bucket["to"], now)
        bucket_payload.append({
            "mttr_h": _round(metrics["mttr_h"]),
            "mttr_n": metrics["mttr_n"],
            "mtbf_h": _round(metrics["mtbf_h"]),
            "mtbf_n": metrics["mtbf_n"],
            "label": bucket["label"],
            "from": bucket["from"].isoformat(),
            "to": bucket["to"].isoformat(),
            "failures": bucket["failures"],
            "downtime_h": _round(bucket["downtime_h"]),
            "types": bucket["types"],
            "cost": {key: _round(value) for key, value in bucket["cost"].items()},
        })

    # --- machines (table + Pareto) ---
    machine_rows: dict[int, dict[str, Any]] = {}
    for item in in_range:
        row = machine_rows.setdefault(item["machine_id"], {
            "machine_id": item["machine_id"],
            "name": item["machine_name"],
            "machine_type": item["machine_type"],
            "serial_number": item["serial_number"],
            "shifts_per_day": normalize_shifts(item.get("shifts_per_day")),
            "work_start_hour": normalize_start_hour(item.get("work_start_hour")),
            "label": machine_label(item["machine_name"], item["machine_type"]),
            "events": 0, "failures": 0, "downtime_h": 0.0, "closed": 0, "closed_downtime_h": 0.0,
            "cost_total": 0.0, "last_failure": None,
        })
        row["events"] += 1
        row["cost_total"] += _number(item["total_cost"])
        if item["event_type"] == FAILURE_TYPE:
            row["failures"] += 1
            row["downtime_h"] += _number(item["downtime_hours"])
            if item.get("repaired_at"):
                row["closed"] += 1
                row["closed_downtime_h"] += _number(item["downtime_hours"])
            occurred = item["occurrence_at"].isoformat(timespec="minutes")
            if row["last_failure"] is None or occurred > row["last_failure"]:
                row["last_failure"] = occurred
    intervals_by_machine: dict[int, list[float]] = defaultdict(list)
    for moment, machine, hours in intervals:
        if start <= moment <= end:
            intervals_by_machine[machine].append(hours)
    machines = []
    for row in machine_rows.values():
        machine_intervals = intervals_by_machine.get(row["machine_id"], [])
        machines.append({
            "machine_id": row["machine_id"],
            "name": row["name"],
            "machine_type": row["machine_type"],
            "serial_number": row["serial_number"],
            "shifts_per_day": row["shifts_per_day"],
            "work_start_hour": row["work_start_hour"],
            "label": row["label"],
            "events": row["events"],
            "failures": row["failures"],
            "downtime_h": _round(row["downtime_h"]),
            "mttr_h": _round(row["closed_downtime_h"] / row["closed"]) if row["closed"] else None,
            "mtbf_h": _round(_mean(machine_intervals)),
            "mtbf_n": len(machine_intervals),
            "cost_total": _round(row["cost_total"]),
            "last_failure": row["last_failure"],
        })
    machines.sort(key=lambda row: (-(row["downtime_h"] or 0), -row["failures"], row["label"].lower()))

    pareto_metric = "downtime_h" if any(row["downtime_h"] for row in machines) else "failures"
    ranked = sorted(
        (row for row in machines if row["failures"] > 0),
        key=lambda row: (-(row[pareto_metric] or 0), row["label"].lower()),
    )
    pareto_total = sum(row[pareto_metric] or 0 for row in ranked)
    pareto_items = []
    cumulative = 0.0
    for row in ranked[:PARETO_LIMIT]:
        cumulative += row[pareto_metric] or 0
        pareto_items.append({
            "machine_id": row["machine_id"],
            "label": row["label"],
            "name": row["name"],
            "machine_type": row["machine_type"],
            "serial_number": row["serial_number"],
            "value": row[pareto_metric],
            "cum_pct": _round(cumulative / pareto_total * 100, 1) if pareto_total else 0.0,
        })

    # --- overdue planned events (independent of the selected period) ---
    overdue_events = sorted(
        (item for item in scheduled if item["status"] != "done" and item["planned_at"] < now),
        key=lambda item: item["planned_at"],
    )
    overdue = [
        {
            "id": item.get("id"),
            "machine": machine_label(item["machine_name"], item["machine_type"]),
            "event_type": item["event_type"],
            "description": item.get("description") or "",
            "planned_at": item["planned_at"].isoformat(timespec="minutes"),
            "days_overdue": (today - item["planned_at"].date()).days,
        }
        for item in overdue_events[:OVERDUE_LIMIT]
    ]

    return {
        "meta": {
            "preset": preset,
            "from": start.isoformat(),
            "to": end.isoformat(),
            "previous_from": previous[0].isoformat() if previous else None,
            "previous_to": previous[1].isoformat() if previous else None,
            "grouping": grouping,
            "machine_id": machine_id,
            "record_count": current_metrics["record_count"],
            "mtbf_note": "MTBF liczony w godzinach pracy maszyny: okno pracy (godzina startu i liczba zmian × 8 h, ustawiane w panelu maszyn; domyślnie 1 zmiana od 7:00) tylko w dni i zmiany pracy fabryki (Ustawienia). Święta nie są odejmowane.",
        },
        "kpis": build_kpis(current_metrics, previous_metrics),
        "buckets": bucket_payload,
        "machines": machines,
        "machine_costs": machine_cost_items(in_range),
        "pareto": {"metric": pareto_metric, "items": pareto_items},
        "overdue": {"total": len(overdue_events), "items": overdue},
    }
