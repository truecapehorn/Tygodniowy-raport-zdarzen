"""Części zamienne: katalog, zdjęcia i rozliczanie zużycia w rekordach."""

from __future__ import annotations

import io
import json
import math
import re
import sqlite3
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from flask import (abort, flash, g, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

SPARE_PART_EXPORT_COLUMNS = [
    "Maszyna",
    "Typ maszyny",
    "Numer seryjny",
    "Nazwa części",
    "SKU / indeks",
    "Kategoria",
    "Ilość na stanie",
    "Ilość minimalna",
    "Jednostka",
    "Koszt jednostkowy [PLN]",
    "Lokalizacja",
    "Uwagi",
    "Zdjęcia części",
]

SPARE_PART_IMPORT_HEADER_ALIASES = {
    "maszyna": "machine_name",
    "nazwa maszyny": "machine_name",
    "typ maszyny": "machine_type",
    "typ model": "machine_type",
    "model": "machine_type",
    "numer seryjny": "serial_number",
    "numer": "serial_number",
    "nazwa czesci": "name",
    "czesc": "name",
    "sku indeks": "sku",
    "sku": "sku",
    "indeks": "sku",
    "kategoria": "category",
    "ilosc na stanie": "quantity",
    "ilosc": "quantity",
    "ilosc minimalna": "min_quantity",
    "minimum": "min_quantity",
    "jednostka": "unit",
    "koszt jednostkowy pln": "unit_cost",
    "koszt jednostkowy": "unit_cost",
    "lokalizacja": "location",
    "uwagi": "notes",
    "zdjecia czesci": "images",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS spare_parts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    machine_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    sku TEXT,
    category TEXT,
    quantity REAL NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    min_quantity REAL NOT NULL DEFAULT 0 CHECK (min_quantity >= 0),
    unit TEXT NOT NULL DEFAULT 'szt.',
    unit_cost REAL,
    location TEXT,
    image TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spare_part_machines (
    part_id INTEGER NOT NULL,
    machine_id INTEGER NOT NULL,
    PRIMARY KEY(part_id, machine_id),
    FOREIGN KEY(part_id) REFERENCES spare_parts(id) ON DELETE CASCADE,
    FOREIGN KEY(machine_id) REFERENCES machines(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS spare_part_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    part_id INTEGER NOT NULL,
    filename TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    FOREIGN KEY(part_id) REFERENCES spare_parts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS spare_part_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    part_id INTEGER NOT NULL,
    filename TEXT NOT NULL UNIQUE,
    original_filename TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(part_id) REFERENCES spare_parts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS record_parts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id INTEGER NOT NULL,
    part_id INTEGER,
    part_name TEXT NOT NULL,
    unit TEXT NOT NULL,
    quantity REAL NOT NULL CHECK (quantity > 0)
);
CREATE INDEX IF NOT EXISTS ix_spare_parts_machine ON spare_parts(machine_id);
CREATE INDEX IF NOT EXISTS ix_spare_part_machines_machine ON spare_part_machines(machine_id);
CREATE INDEX IF NOT EXISTS ix_spare_part_images_part ON spare_part_images(part_id);
CREATE INDEX IF NOT EXISTS ix_spare_part_attachments_part ON spare_part_attachments(part_id);
CREATE INDEX IF NOT EXISTS ix_record_parts_record ON record_parts(record_id);
"""

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _number(value: Any, label: str, optional: bool = False) -> float | None:
    text = str(value if value is not None else "").strip().replace(",", ".")
    if not text:
        if optional:
            return None
        raise ValueError(f"{label}: podaj liczbę.")
    try:
        number = float(text)
    except ValueError:
        raise ValueError(f"{label}: nieprawidłowa liczba.") from None
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{label}: wartość nie może być ujemna.")
    return round(number, 3)


def is_low(part: Any) -> bool:
    return part["quantity"] <= part["min_quantity"]


def migrate_legacy_images(db: sqlite3.Connection) -> None:
    """Move the legacy single-image field into the part image collection."""
    for row in db.execute(
        "SELECT id, image FROM spare_parts WHERE image IS NOT NULL AND trim(image) != ''"
    ):
        db.execute(
            "INSERT OR IGNORE INTO spare_part_images(part_id, filename, created_at) VALUES (?, ?, ?)",
            (row["id"], row["image"], _now()),
        )


def migrate_legacy_image_directories(db: sqlite3.Connection, upload_dir: str) -> int:
    """Move flat legacy part images into their ID directories and update database paths."""
    root = _image_dir(upload_dir)
    rows = db.execute(
        "SELECT id, part_id, filename FROM spare_part_images ORDER BY id"
    ).fetchall()
    moved: list[tuple[Path, Path]] = []
    migrated = 0
    try:
        with db:
            for row in rows:
                relative_path = PurePosixPath(row["filename"].replace("\\", "/"))
                if (
                    relative_path.is_absolute()
                    or len(relative_path.parts) != 1
                    or relative_path.name in {".", ".."}
                    or ":" in relative_path.name
                ):
                    continue
                old_name = relative_path.name
                source = root / old_name
                part_dir = _part_dir(upload_dir, row["part_id"])
                target = part_dir / old_name
                target_name = f"{row['part_id']}/{old_name}"
                other_reference = db.execute(
                    "SELECT 1 FROM spare_part_images WHERE filename = ? AND id != ?",
                    (target_name, row["id"]),
                ).fetchone()

                if source.is_file():
                    part_dir.mkdir(parents=True, exist_ok=True)
                    while target.exists() or other_reference:
                        target = part_dir / f"{uuid.uuid4().hex[:12]}_{old_name}"
                        target_name = f"{row['part_id']}/{target.name}"
                        other_reference = db.execute(
                            "SELECT 1 FROM spare_part_images WHERE filename = ? AND id != ?",
                            (target_name, row["id"]),
                        ).fetchone()
                    source.replace(target)
                    moved.append((source, target))
                elif not target.is_file() or other_reference:
                    continue

                db.execute(
                    "UPDATE spare_part_images SET filename = ? WHERE id = ?",
                    (target_name, row["id"]),
                )
                db.execute(
                    "UPDATE spare_parts SET image = ? WHERE id = ? AND image = ?",
                    (target_name, row["part_id"], old_name),
                )
                migrated += 1
    except (OSError, sqlite3.Error):
        for source, target in reversed(moved):
            if target.is_file() and not source.exists():
                target.replace(source)
        raise
    return migrated


def _header_key(value: Any) -> str:
    normalized = unicodedata.normalize("NFKD", str(value))
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").casefold()
    return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()


def _part_match_key(value: Any) -> str:
    return _header_key(str(value).replace("Ł", "L").replace("ł", "l"))


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _import_spare_parts_workbook(binary_content: bytes) -> list[tuple[int, dict[str, Any]]]:
    workbook = load_workbook(io.BytesIO(binary_content), data_only=True, read_only=True)
    try:
        rows = list(workbook.active.iter_rows(values_only=True))
    finally:
        workbook.close()
    if not rows:
        raise ValueError("Plik Excel jest pusty.")

    required = {"machine_name", "machine_type", "serial_number", "name"}
    header_row_index = None
    header_map: dict[str, int] = {}
    for row_index, row in enumerate(rows[:10]):
        candidate: dict[str, int] = {}
        for column_index, header in enumerate(row):
            if header is not None:
                field = SPARE_PART_IMPORT_HEADER_ALIASES.get(_header_key(header))
                if field:
                    candidate.setdefault(field, column_index)
        if required.issubset(candidate):
            header_row_index = row_index
            header_map = candidate
            break
    if header_row_index is None:
        raise ValueError(
            "Nie rozpoznano nagłówków. Wymagane są: Maszyna, Typ maszyny, "
            "Numer seryjny i Nazwa części."
        )

    prepared: list[tuple[int, dict[str, Any]]] = []
    for row_number, values in enumerate(rows[header_row_index + 1:], start=header_row_index + 2):
        if not any(value not in (None, "") for value in values):
            continue
        item: dict[str, Any] = {
            field: _optional_text(
                values[column] if column < len(values) else None
            )
            for field, column in header_map.items()
            if field in {"machine_name", "machine_type", "serial_number", "name",
                         "sku", "category", "unit", "location", "notes", "images"}
        }
        image_values = item.get("images")
        if image_values:
            image_paths: list[str] = []
            for image in re.split(r"[;\r\n]+", image_values):
                normalized = PurePosixPath(image.strip().replace("\\", "/"))
                parts = normalized.parts
                if parts and parts[0].casefold() == "parts":
                    parts = parts[1:]
                if (
                    normalized.is_absolute()
                    or not parts
                    or ".." in parts
                    or any(":" in component for component in parts)
                ):
                    continue
                image_paths.append("/".join(parts))
            item["images"] = list(dict.fromkeys(image_paths))
        else:
            item["images"] = []
        if not all(item.get(field) for field in required):
            prepared.append((row_number, {"invalid_required": True}))
            continue
        try:
            for field, label in (("quantity", "Ilość na stanie"),
                                 ("min_quantity", "Ilość minimalna"),
                                 ("unit_cost", "Koszt jednostkowy")):
                column = header_map.get(field)
                value = values[column] if column is not None and column < len(values) else None
                item[field] = _number(value, label, optional=True)
        except ValueError as exc:
            raise ValueError(f"Wiersz {row_number}: {exc}") from exc
        prepared.append((row_number, item))
    return prepared


# ── Zużycie w rekordach (funkcje nie robią commit) ───────────────

def parse_used_parts(raw: Any) -> list[dict[str, Any]] | None:
    """None oznacza „nie zmieniaj zużycia”, pusta lista - „usuń zużycie”."""
    if raw is None or raw == "":
        return None
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
        parsed: list[dict[str, Any]] = []
        for item in items:
            if item.get("new_name"):
                parsed.append({"new_name": str(item["new_name"]).strip()})
                continue
            quantity = _number(item.get("quantity"), "Zużyta ilość")
            if not quantity:
                raise ValueError("Zużyta ilość musi być większa od zera.")
            parsed.append({"part_id": int(item["part_id"]), "quantity": quantity})
        return parsed
    except (TypeError, KeyError, AttributeError, json.JSONDecodeError):
        raise ValueError("Nieprawidłowe dane zużytych części.") from None


def _warn(message: str) -> None:
    g.setdefault("part_warnings", []).append(message)


def _change_stock(db: sqlite3.Connection, part_id: int, delta: float) -> None:
    """Zmienia stan o delta; warunek w UPDATE chroni przed stanem ujemnym."""
    cursor = db.execute(
        "UPDATE spare_parts SET quantity = ROUND(quantity + ?, 3), updated_at = ? "
        "WHERE id = ? AND ROUND(quantity + ?, 3) >= 0",
        (delta, _now(), part_id, delta),
    )
    part = db.execute("SELECT * FROM spare_parts WHERE id = ?", (part_id,)).fetchone()
    if part is None:
        raise ValueError("Wybrana część nie istnieje.")
    if cursor.rowcount == 0:
        raise ValueError(
            f"Za mało części „{part['name']}” na stanie "
            f"(dostępne: {part['quantity']:g} {part['unit']})."
        )
    if delta < 0 and is_low(part):
        _warn(
            f"Niski stan części „{part['name']}”: {part['quantity']:g} {part['unit']} "
            f"(minimum {part['min_quantity']:g})."
        )


def apply_record_parts(db: sqlite3.Connection, record_id: int, machine_id: int,
                       items: list[dict[str, Any]] | None) -> None:
    """Ustawia zużycie rekordu i koryguje magazyn tylko o różnicę."""
    if items is None:
        return
    wanted: dict[int, float] = {}
    for item in items:
        if "new_name" in item:
            _add_catalog_stub(db, record_id, machine_id, item["new_name"])
        else:
            wanted[item["part_id"]] = round(wanted.get(item["part_id"], 0) + item["quantity"], 3)
    current = {
        row["part_id"]: row["quantity"]
        for row in db.execute(
            "SELECT part_id, SUM(quantity) AS quantity FROM record_parts "
            "WHERE record_id = ? AND part_id IS NOT NULL GROUP BY part_id", (record_id,))
    }
    for part_id in set(wanted) | set(current):
        before, after = current.get(part_id, 0), wanted.get(part_id, 0)
        if before == after:
            continue
        _change_stock(db, part_id, round(before - after, 3))
        db.execute("DELETE FROM record_parts WHERE record_id = ? AND part_id = ?", (record_id, part_id))
        if after:
            db.execute(
                "INSERT INTO record_parts(record_id, part_id, part_name, unit, quantity) "
                "SELECT ?, id, name, unit, ? FROM spare_parts WHERE id = ?",
                (record_id, after, part_id))


def _add_catalog_stub(db: sqlite3.Connection, record_id: int, machine_id: int, name: str) -> None:
    """Nowa część wpisana w rekordzie: trafia do katalogu (stan 0) i do pola tekstowego."""
    if not name:
        return
    exists = db.execute(
        """
        SELECT 1 FROM spare_parts p
        JOIN spare_part_machines pm ON pm.part_id = p.id
        WHERE pm.machine_id = ? AND p.name = ?
        """,
        (machine_id, name),
    ).fetchone()
    if not exists:
        part_id = db.execute(
            "INSERT INTO spare_parts(machine_id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (machine_id, name, _now(), _now())).lastrowid
        db.execute(
            "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
            (part_id, machine_id),
        )
    row = db.execute("SELECT replaced_parts FROM repair_records WHERE id = ?", (record_id,)).fetchone()
    text = (row["replaced_parts"] or "").strip()
    if name not in text:
        db.execute("UPDATE repair_records SET replaced_parts = ? WHERE id = ?",
                   (f"{text}\n{name}".strip(), record_id))


def record_parts(db: sqlite3.Connection, record_id: int) -> list[dict[str, Any]]:
    return [dict(row) for row in db.execute(
        "SELECT rp.part_id, rp.part_name, sp.sku, rp.unit, rp.quantity "
        "FROM record_parts rp LEFT JOIN spare_parts sp ON sp.id = rp.part_id "
        "WHERE rp.record_id = ? ORDER BY rp.id",
        (record_id,))]


def release_record_parts(db: sqlite3.Connection, record_id: int) -> None:
    """Rekord trafia do kosza: części wracają na stan."""
    for row in record_parts(db, record_id):
        if row["part_id"] is not None:
            _change_stock(db, row["part_id"], row["quantity"])
    db.execute("DELETE FROM record_parts WHERE record_id = ?", (record_id,))


def restore_record_parts(db: sqlite3.Connection, record_id: int, rows: list[dict[str, Any]]) -> None:
    """Przywrócenie rekordu z kosza ponownie pobiera części z magazynu."""
    for row in rows:
        part_id = row["part_id"]
        if part_id is not None and db.execute(
                "SELECT 1 FROM spare_parts WHERE id = ?", (part_id,)).fetchone() is None:
            part_id = None
        if part_id is not None:
            _change_stock(db, part_id, -row["quantity"])
        db.execute(
            "INSERT INTO record_parts(record_id, part_id, part_name, unit, quantity) VALUES (?, ?, ?, ?, ?)",
            (record_id, part_id, row["part_name"], row["unit"], row["quantity"]))


# ── Zdjęcia ──────────────────────────────────────────────────────

def _image_dir(upload_dir: str) -> Path:
    return Path(upload_dir) / "parts"


def _part_dir(upload_dir: str, part_id: int) -> Path:
    return _image_dir(upload_dir) / str(part_id)


def _save_part_file(
    file_storage: Any, upload_dir: str, part_id: int, max_bytes: int | None
) -> tuple[str, bool, str]:
    original_filename = secure_filename(file_storage.filename or "")
    if not original_filename:
        raise ValueError("Nieprawidłowa nazwa pliku.")
    suffix = Path(original_filename).suffix.lower()
    data = file_storage.read()
    if max_bytes and len(data) > max_bytes:
        raise ValueError("Plik przekracza dozwolony rozmiar.")
    is_image = suffix in IMAGE_EXTENSIONS
    if is_image:
        looks_like_image = (
            data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        )
        if not looks_like_image:
            raise ValueError("Plik nie jest prawidłowym obrazem.")
    name = f"{uuid.uuid4().hex[:12]}_{Path(original_filename).stem[:60]}{suffix}"
    directory = _part_dir(upload_dir, part_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(data)
    return f"{part_id}/{name}", is_image, original_filename


def save_image(
    file_storage: Any, upload_dir: str, max_bytes: int | None, part_id: int
) -> str:
    filename, is_image, _ = _save_part_file(file_storage, upload_dir, part_id, max_bytes)
    if not is_image:
        delete_image(upload_dir, filename)
        raise ValueError("Zdjęcie musi być w formacie PNG, JPG, GIF lub WEBP.")
    return filename


def image_rows(db: sqlite3.Connection, part_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT id, filename FROM spare_part_images WHERE part_id = ? ORDER BY id",
        (part_id,),
    ).fetchall()


def attachment_rows(db: sqlite3.Connection, part_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT id, filename, original_filename FROM spare_part_attachments "
        "WHERE part_id = ? ORDER BY id",
        (part_id,),
    ).fetchall()


def delete_image(upload_dir: str, name: str | None) -> None:
    if name:
        relative_path = Path(name.replace("\\", "/"))
        if relative_path.is_absolute() or ".." in relative_path.parts:
            return
        path = _image_dir(upload_dir) / relative_path
        path.unlink(missing_ok=True)
        try:
            path.parent.rmdir()
        except OSError:
            pass


def delete_machine_parts(db: sqlite3.Connection, machine_id: int, upload_dir: str) -> None:
    """Usuwa przypisania do maszyny, zachowując części przypisane także gdzie indziej."""
    db.execute(
        "DELETE FROM record_parts WHERE record_id IN (SELECT id FROM repair_records WHERE machine_id = ?)",
        (machine_id,))
    orphan_query = """
        SELECT pm.part_id
        FROM spare_part_machines pm
        WHERE pm.machine_id = ?
          AND NOT EXISTS (
              SELECT 1 FROM spare_part_machines other
              WHERE other.part_id = pm.part_id AND other.machine_id != ?
          )
    """
    orphan_params = (machine_id, machine_id)
    orphan_ids = [row["part_id"] for row in db.execute(orphan_query, orphan_params).fetchall()]
    if orphan_ids:
        db.execute(
            f"UPDATE record_parts SET part_id = NULL WHERE part_id IN ({orphan_query})",
            orphan_params,
        )
        images = db.execute(
            f"SELECT filename FROM spare_part_images WHERE part_id IN ({orphan_query})",
            orphan_params,
        ).fetchall()
        for image in images:
            delete_image(upload_dir, image["filename"])
        attachments = db.execute(
            f"SELECT filename FROM spare_part_attachments WHERE part_id IN ({orphan_query})",
            orphan_params,
        ).fetchall()
        for attachment in attachments:
            delete_image(upload_dir, attachment["filename"])
        part_images = db.execute(
            f"SELECT image FROM spare_parts WHERE id IN ({orphan_query})", orphan_params
        ).fetchall()
        for image in part_images:
            delete_image(upload_dir, image["image"])
        db.execute(
            f"DELETE FROM spare_part_images WHERE part_id IN ({orphan_query})", orphan_params
        )
        db.execute(
            f"DELETE FROM spare_parts WHERE id IN ({orphan_query})", orphan_params
        )
    db.execute("DELETE FROM spare_part_machines WHERE machine_id = ?", (machine_id,))
    db.execute(
        """
        UPDATE spare_parts
        SET machine_id = (
            SELECT MIN(machine_id) FROM spare_part_machines
            WHERE spare_part_machines.part_id = spare_parts.id
        )
        WHERE machine_id = ?
          AND EXISTS (
              SELECT 1 FROM spare_part_machines
              WHERE spare_part_machines.part_id = spare_parts.id
          )
        """,
        (machine_id,),
    )


# ── Widoki ───────────────────────────────────────────────────────

def register(app: Any, get_db: Callable, has_permission: Callable, log_activity: Callable) -> None:
    def allowed(permission: str) -> bool:
        return bool(app.config.get("TESTING")) or has_permission(permission)

    def rights() -> dict[str, bool]:
        return {
            "can_add": allowed("can_create_records"),
            "can_edit": allowed("can_edit_records"),
            "can_delete": allowed("can_delete_records"),
        }

    def require_parts_access() -> None:
        if not any(
            allowed(permission)
            for permission in (
                "can_view_records",
                "can_create_records",
                "can_edit_records",
                "can_delete_records",
            )
        ):
            abort(403)

    def require(permission: str) -> None:
        if not allowed(permission):
            abort(403)

    def machine_or_404(machine_id: int) -> sqlite3.Row:
        row = get_db().execute("SELECT * FROM machines WHERE id = ?", (machine_id,)).fetchone()
        return row or abort(404)

    def part_or_404(part_id: int) -> sqlite3.Row:
        row = get_db().execute("SELECT * FROM spare_parts WHERE id = ?", (part_id,)).fetchone()
        return row or abort(404)

    def log(action: str, details: str, part_id: int) -> None:
        log_activity(action, details, target_type="spare_part", target_id=part_id)

    def require_admin() -> None:
        if not app.config.get("TESTING") and session.get("role") != "admin":
            abort(403)

    @app.route("/admin/spare-parts/export")
    def admin_export_spare_parts():
        require_admin()
        rows = get_db().execute(
            """
            SELECT p.id, m.name AS machine_name, m.machine_type, m.serial_number,
                   p.name, p.sku, p.category, p.quantity, p.min_quantity, p.unit,
                   p.unit_cost, p.location, p.notes
            FROM spare_parts p
            JOIN spare_part_machines pm ON pm.part_id = p.id
            JOIN machines m ON m.id = pm.machine_id
            ORDER BY m.name COLLATE NOCASE, m.machine_type COLLATE NOCASE,
                     m.serial_number COLLATE NOCASE, p.name COLLATE NOCASE
            """
        ).fetchall()
        image_names: dict[int, list[str]] = {}
        for image in get_db().execute(
            "SELECT part_id, filename FROM spare_part_images ORDER BY part_id, id"
        ):
            image_names.setdefault(image["part_id"], []).append(f"parts/{image['filename']}")
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "CZĘŚCI ZAMIENNE"
        sheet.append(SPARE_PART_EXPORT_COLUMNS)
        for row in rows:
            sheet.append([
                *(row[column] for column in (
                    "machine_name", "machine_type", "serial_number", "name", "sku",
                    "category", "quantity", "min_quantity", "unit", "unit_cost",
                    "location", "notes",
                )),
                "; ".join(image_names.get(row["id"], [])),
            ])
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for column, width in enumerate((24, 24, 20, 32, 20, 20, 18, 18, 14, 24, 24, 40, 48), start=1):
            sheet.column_dimensions[chr(64 + column)].width = width

        output = io.BytesIO()
        workbook.save(output)
        output.seek(0)
        log_activity(
            "export_spare_parts",
            "Wyeksportowano katalog części zamiennych do pliku Excel.",
            target_type="spare_parts",
        )
        return send_file(
            output,
            as_attachment=True,
            download_name="czesci_zamienne.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    @app.route("/admin/spare-parts/import", methods=["POST"])
    def admin_import_spare_parts():
        require_admin()
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            flash("Wybierz plik Excel do importu.", "error")
            return redirect(url_for("data_page", _anchor="spare-parts-transfer"))
        try:
            prepared = _import_spare_parts_workbook(upload.read())
        except (ValueError, zipfile.BadZipFile, InvalidFileException, OSError) as exc:
            flash(f"Nie udało się zaimportować części zamiennych: {exc}", "error")
            return redirect(url_for("data_page", _anchor="spare-parts-transfer"))

        db = get_db()
        machines: dict[tuple[str, str, str], list[int]] = {}
        for machine in db.execute("SELECT id, name, machine_type, serial_number FROM machines"):
            key = tuple(_header_key(machine[field]) for field in ("name", "machine_type", "serial_number"))
            machines.setdefault(key, []).append(machine["id"])
        part_cache: dict[tuple[int, str, str], list[dict[str, Any]]] = {}
        for row in db.execute(
            """
            SELECT p.id, pm.machine_id, p.name, p.sku
            FROM spare_parts p JOIN spare_part_machines pm ON pm.part_id = p.id
            """
        ):
            part = dict(row)
            for kind, value in (("name", part["name"]), ("sku", part["sku"])):
                if value:
                    part_cache.setdefault((part["machine_id"], kind, _header_key(value)), []).append(part)

        created = updated = skipped = 0
        warnings: list[str] = []
        timestamp = _now()
        with db:
            for row_number, item in prepared:
                if item.get("invalid_required"):
                    skipped += 1
                    warnings.append(f"Wiersz {row_number}: brak danych maszyny lub nazwy części.")
                    continue
                machine_key = tuple(
                    _header_key(item[field]) for field in ("machine_name", "machine_type", "serial_number")
                )
                machine_matches = machines.get(machine_key, [])
                if len(machine_matches) != 1:
                    skipped += 1
                    reason = "maszyna nie istnieje" if not machine_matches else "maszyna jest niejednoznaczna"
                    warnings.append(f"Wiersz {row_number}: {reason} w bazie.")
                    continue
                machine_id = machine_matches[0]
                match_field = "sku" if item.get("sku") else "name"
                match_key = _header_key(item.get(match_field) or item["name"])
                matches = part_cache.get((machine_id, match_field, match_key), [])
                if len(matches) > 1:
                    skipped += 1
                    warnings.append(f"Wiersz {row_number}: dopasowano kilka części.")
                    continue

                existing = matches[0] if matches else None
                quantity = item.get("quantity")
                minimum = item.get("min_quantity")
                unit_cost = item.get("unit_cost")
                if existing:
                    new_values = {
                        "name": item["name"],
                        "sku": item.get("sku") or existing["sku"],
                        "category": item.get("category"),
                        "quantity": quantity if quantity is not None else None,
                        "min_quantity": minimum if minimum is not None else None,
                        "unit": item.get("unit"),
                        "unit_cost": unit_cost,
                        "location": item.get("location"),
                        "notes": item.get("notes"),
                    }
                    db.execute(
                        """
                        UPDATE spare_parts SET
                            name = COALESCE(?, name), sku = COALESCE(?, sku),
                            category = COALESCE(?, category),
                            quantity = COALESCE(?, quantity),
                            min_quantity = COALESCE(?, min_quantity),
                            unit = COALESCE(?, unit), unit_cost = COALESCE(?, unit_cost),
                            location = COALESCE(?, location), notes = COALESCE(?, notes),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (*new_values.values(), timestamp, existing["id"]),
                    )
                    for kind, old_value in (("name", existing["name"]), ("sku", existing["sku"])):
                        if old_value:
                            old_key = (machine_id, kind, _header_key(old_value))
                            part_cache[old_key].remove(existing)
                            if not part_cache[old_key]:
                                del part_cache[old_key]
                    existing.update({
                        key: value for key, value in new_values.items() if value is not None
                    })
                    for kind, value in (("name", existing["name"]), ("sku", existing["sku"])):
                        if value:
                            part_cache.setdefault((machine_id, kind, _header_key(value)), []).append(existing)
                    updated += 1
                else:
                    values = {
                        "machine_id": machine_id,
                        "name": item["name"],
                        "sku": item.get("sku"),
                        "category": item.get("category"),
                        "quantity": quantity if quantity is not None else 0,
                        "min_quantity": minimum if minimum is not None else 0,
                        "unit": item.get("unit") or "szt.",
                        "unit_cost": unit_cost,
                        "location": item.get("location"),
                        "notes": item.get("notes"),
                        "created_at": timestamp,
                        "updated_at": timestamp,
                    }
                    part_id = db.execute(
                        f"INSERT INTO spare_parts({', '.join(values)}) "
                        f"VALUES ({', '.join('?' for _ in values)})",
                        list(values.values()),
                    ).lastrowid
                    db.execute(
                        "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
                        (part_id, machine_id),
                    )
                    inserted = {"id": part_id, **values}
                    for kind, value in (("name", inserted["name"]), ("sku", inserted["sku"])):
                        if value:
                            part_cache.setdefault((machine_id, kind, _header_key(value)), []).append(inserted)
                    created += 1
                target_part_id = existing["id"] if existing else part_id
                for filename in item.get("images", []):
                    image_path = _image_dir(app.config["UPLOAD_DIR"]) / filename
                    if not image_path.is_file():
                        warnings.append(
                            f"Wiersz {row_number}: nie znaleziono pliku zdjęcia „{filename}”."
                        )
                        continue
                    linked_image = db.execute(
                        "SELECT part_id FROM spare_part_images WHERE filename = ?",
                        (filename,),
                    ).fetchone()
                    if linked_image:
                        if linked_image["part_id"] != target_part_id:
                            warnings.append(
                                f"Wiersz {row_number}: zdjęcie „{filename}” jest już przypisane do innej części."
                            )
                        continue
                    db.execute(
                        "INSERT INTO spare_part_images(part_id, filename, created_at) VALUES (?, ?, ?)",
                        (target_part_id, filename, timestamp),
                    )
                    db.execute(
                        "UPDATE spare_parts SET image = COALESCE(image, ?) WHERE id = ?",
                        (filename, target_part_id),
                    )

        log_activity(
            "import_spare_parts",
            f"Zaimportowano katalog części: dodano {created}, zaktualizowano {updated}, pominięto {skipped}.",
            target_type="spare_parts",
        )
        flash(
            f"Import zakończony. Dodano: {created}, zaktualizowano: {updated}, pominięto: {skipped}."
            + (f" Uwagi: {'; '.join(warnings[:5])}" if warnings else ""),
            "success",
        )
        return redirect(url_for("data_page", _anchor="spare-parts-transfer"))

    @app.route("/parts")
    def parts_machines():
        require_parts_access()
        query = request.args.get("q", "").strip()
        needle = query.casefold()
        machines = get_db().execute(
            """
            SELECT m.id, m.name, m.machine_type, m.serial_number, m.machine_category,
                   COUNT(p.id) AS positions,
                   COALESCE(SUM(p.quantity), 0) AS total,
                   COALESCE(SUM(p.quantity <= p.min_quantity), 0) AS low
            FROM machines m
            LEFT JOIN spare_part_machines pm ON pm.machine_id = m.id
            LEFT JOIN spare_parts p ON p.id = pm.part_id
            GROUP BY m.id ORDER BY m.name COLLATE NOCASE, m.serial_number
            """).fetchall()
        if needle:
            matching_part_machines = {
                part["machine_id"]
                for part in get_db().execute(
                    """
                    SELECT pm.machine_id, p.name, p.sku, p.notes
                    FROM spare_part_machines pm JOIN spare_parts p ON p.id = pm.part_id
                    """
                )
                if needle in f"{part['name']} {part['sku'] or ''} {part['notes'] or ''}".casefold()
            }
            machine_fields = ("name", "machine_type", "serial_number", "machine_category")
            machines = [
                machine for machine in machines
                if machine["id"] in matching_part_machines
                or needle in " ".join(str(machine[field] or "") for field in machine_fields).casefold()
            ]
        return render_template("parts_machines.html", machines=machines, query=query)

    @app.route("/parts/list")
    def parts_catalog():
        require_parts_access()
        query = request.args.get("q", "").strip()
        low_only = request.args.get("low") == "1"
        rows = get_db().execute(
            """
            SELECT p.*,
                   (
                       SELECT GROUP_CONCAT(machine_label, ', ')
                       FROM (
                           SELECT m.name || ' · ' || m.machine_type || ' · ' || m.serial_number
                                  AS machine_label
                           FROM spare_part_machines pm
                           JOIN machines m ON m.id = pm.machine_id
                           WHERE pm.part_id = p.id
                           ORDER BY m.name COLLATE NOCASE, m.serial_number COLLATE NOCASE
                       )
                   ) AS machine_names
            FROM spare_parts p
            ORDER BY p.name COLLATE NOCASE, p.id
            """
        ).fetchall()
        images_by_part: dict[int, list[sqlite3.Row]] = {}
        attachments_by_part: dict[int, list[sqlite3.Row]] = {}
        if rows:
            placeholders = ", ".join("?" for _ in rows)
            part_ids = [row["id"] for row in rows]
            for image in get_db().execute(
                f"SELECT id, part_id FROM spare_part_images WHERE part_id IN ({placeholders}) ORDER BY id",
                part_ids,
            ):
                images_by_part.setdefault(image["part_id"], []).append(image)
            for attachment in get_db().execute(
                f"SELECT id, part_id, original_filename FROM spare_part_attachments "
                f"WHERE part_id IN ({placeholders}) ORDER BY id",
                part_ids,
            ):
                attachments_by_part.setdefault(attachment["part_id"], []).append(attachment)
        needle = query.casefold()
        parts = [
            {
                **dict(part),
                "images": images_by_part.get(part["id"], []),
                "attachments": attachments_by_part.get(part["id"], []),
            }
            for part in rows
            if (not needle or needle in " ".join(
                str(part[field] or "")
                for field in ("name", "sku", "category", "notes", "location", "machine_names")
            ).casefold())
            and (not low_only or is_low(part))
        ]
        return render_template(
            "parts_catalog.html", parts=parts, query=query, low_only=low_only, **rights()
        )

    @app.route("/parts/machine/<int:machine_id>")
    def parts_list(machine_id: int):
        require_parts_access()
        machine = machine_or_404(machine_id)
        query = request.args.get("q", "").strip()
        low_only = request.args.get("low") == "1"
        rows = get_db().execute(
            """
            SELECT p.* FROM spare_parts p
            JOIN spare_part_machines pm ON pm.part_id = p.id
            WHERE pm.machine_id = ? ORDER BY p.name COLLATE NOCASE
            """,
            (machine_id,)).fetchall()
        images_by_part: dict[int, list[sqlite3.Row]] = {}
        attachments_by_part: dict[int, list[sqlite3.Row]] = {}
        if rows:
            placeholders = ", ".join("?" for _ in rows)
            part_ids = [row["id"] for row in rows]
            for image in get_db().execute(
                f"SELECT id, part_id FROM spare_part_images WHERE part_id IN ({placeholders}) ORDER BY id",
                part_ids,
            ):
                images_by_part.setdefault(image["part_id"], []).append(image)
            for attachment in get_db().execute(
                f"SELECT id, part_id, original_filename FROM spare_part_attachments "
                f"WHERE part_id IN ({placeholders}) ORDER BY id",
                part_ids,
            ):
                attachments_by_part.setdefault(attachment["part_id"], []).append(attachment)
        needle = query.casefold()
        parts = [
            {
                **dict(part),
                "images": images_by_part.get(part["id"], []),
                "attachments": attachments_by_part.get(part["id"], []),
            }
            for part in rows
            if (not needle or needle in f"{part['name']} {part['sku'] or ''}".casefold())
            and (not low_only or is_low(part))
        ]
        return render_template("parts_list.html", machine=machine, parts=parts,
                               query=query, low_only=low_only, **rights())

    def part_form(part: sqlite3.Row | None, machine_id: int):
        db = get_db()
        values: Any = dict(part) if part else {"machine_id": machine_id, "quantity": 0,
                                               "min_quantity": 0, "unit": "szt."}
        current_machine_ids = (
            {row["machine_id"] for row in db.execute(
                "SELECT machine_id FROM spare_part_machines WHERE part_id = ?", (part["id"],)
            )}
            if part else ({machine_id} if machine_id else set())
        )
        if part:
            current_machine_ids.add(part["machine_id"])
        selected_machine_ids = set(current_machine_ids)
        if request.method == "POST":
            values = {**values, **request.form.to_dict()}
            if "machine_assignments" in request.form:
                selected_machine_ids = set()
                for raw_id in request.form.getlist("machine_ids"):
                    try:
                        selected_machine_ids.add(int(raw_id))
                    except ValueError:
                        pass
            else:
                legacy_machine_id = request.form.get("machine_id", type=int)
                selected_machine_ids = {legacy_machine_id} if legacy_machine_id else set()
            new_files: list[tuple[str, bool, str]] = []
            try:
                name = request.form.get("name", "").strip()
                if not name:
                    raise ValueError("Nazwa części jest wymagana.")
                assignment_editor = "machine_assignments" in request.form
                raw_machine_ids = (
                    request.form.getlist("machine_ids")
                    if assignment_editor else [request.form.get("machine_id", "")]
                )
                if not raw_machine_ids or any(not raw_id for raw_id in raw_machine_ids):
                    raise ValueError("Przypisz część co najmniej do jednej maszyny.")
                try:
                    submitted_machine_ids = list(dict.fromkeys(int(raw_id) for raw_id in raw_machine_ids))
                except ValueError:
                    raise ValueError("Nieprawidłowe przypisanie maszyny.") from None
                if any(selected_id <= 0 for selected_id in submitted_machine_ids):
                    raise ValueError("Nieprawidłowe przypisanie maszyny.")
                redirect_machine_id = (
                    submitted_machine_ids[0] if not assignment_editor else None
                )
                machine_placeholders = ", ".join("?" for _ in submitted_machine_ids)
                valid_machine_ids = {
                    row["id"] for row in db.execute(
                        f"SELECT id FROM machines WHERE id IN ({machine_placeholders})",
                        submitted_machine_ids,
                    )
                }
                if valid_machine_ids != set(submitted_machine_ids):
                    raise ValueError("Wybierz istniejące maszyny.")
                if part and not assignment_editor:
                    submitted_machine_ids = list(dict.fromkeys([
                        part["machine_id"],
                        *(row["machine_id"] for row in db.execute(
                            "SELECT machine_id FROM spare_part_machines WHERE part_id = ?", (part["id"],)
                        )),
                        *submitted_machine_ids,
                    ]))
                primary_machine_id = (
                    part["machine_id"]
                    if part and part["machine_id"] in submitted_machine_ids
                    else submitted_machine_ids[0]
                )
                remove_ids: set[int] = set()
                for raw_id in request.form.getlist("remove_images"):
                    try:
                        remove_ids.add(int(raw_id))
                    except ValueError:
                        raise ValueError("Nieprawidłowe zdjęcie do usunięcia.") from None
                data = {
                    "machine_id": primary_machine_id,
                    "name": name,
                    "quantity": _number(request.form.get("quantity") or 0, "Ilość na stanie"),
                    "min_quantity": _number(request.form.get("min_quantity") or 0, "Ilość minimalna"),
                    "unit": request.form.get("unit", "").strip() or "szt.",
                    "unit_cost": _number(request.form.get("unit_cost"), "Koszt jednostkowy", optional=True),
                    **{key: request.form.get(key, "").strip() or None
                       for key in ("sku", "category", "location", "notes")},
                }
                uploads = [upload for upload in request.files.getlist("files")
                           if upload and upload.filename]
                image_only_uploads = False
                if not uploads:
                    uploads = [upload for upload in request.files.getlist("images")
                               if upload and upload.filename]
                    image_only_uploads = bool(uploads)
                if not uploads:
                    uploads = [upload for upload in request.files.getlist("image")
                        if upload and upload.filename
                    ]
                    image_only_uploads = bool(uploads)
                remove_all = bool(request.form.get("remove_image")) and not uploads
                data["updated_at"] = _now()
                with db:
                    if part:
                        assignments = ", ".join(f"{column} = ?" for column in data)
                        db.execute(f"UPDATE spare_parts SET {assignments} WHERE id = ?",
                                   [*data.values(), part["id"]])
                        part_id = part["id"]
                    else:
                        data["created_at"] = data["updated_at"]
                        part_id = db.execute(
                            f"INSERT INTO spare_parts({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                            list(data.values())).lastrowid
                    _part_dir(app.config["UPLOAD_DIR"], part_id).mkdir(parents=True, exist_ok=True)
                    db.execute("DELETE FROM spare_part_machines WHERE part_id = ?", (part_id,))
                    db.executemany(
                        "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
                        [(part_id, selected_id) for selected_id in submitted_machine_ids],
                    )
                    current_images = image_rows(db, part_id)
                    removed_images = [
                        image for image in current_images
                        if remove_all or image["id"] in remove_ids
                    ]
                    current_attachments = attachment_rows(db, part_id)
                    remove_attachment_ids: set[int] = set()
                    for raw_id in request.form.getlist("remove_attachments"):
                        try:
                            remove_attachment_ids.add(int(raw_id))
                        except ValueError:
                            raise ValueError("Nieprawidłowy plik do usunięcia.") from None
                    removed_attachments = [
                        attachment for attachment in current_attachments
                        if attachment["id"] in remove_attachment_ids
                    ]
                    for image in removed_images:
                        db.execute(
                            "DELETE FROM spare_part_images WHERE id = ? AND part_id = ?",
                            (image["id"], part_id),
                        )
                    for attachment in removed_attachments:
                        db.execute(
                            "DELETE FROM spare_part_attachments WHERE id = ? AND part_id = ?",
                            (attachment["id"], part_id),
                        )
                    for upload in uploads:
                        new_file = _save_part_file(
                            upload, app.config["UPLOAD_DIR"], part_id,
                            app.config.get("MAX_CONTENT_LENGTH"),
                        )
                        new_files.append(new_file)
                        filename, is_image, original_filename = new_file
                        if image_only_uploads and not is_image:
                            raise ValueError("Zdjęcie musi być w formacie PNG, JPG, GIF lub WEBP.")
                        if is_image:
                            db.execute(
                                "INSERT INTO spare_part_images(part_id, filename, created_at) "
                                "VALUES (?, ?, ?)",
                                (part_id, filename, data["updated_at"]),
                            )
                        else:
                            db.execute(
                                "INSERT INTO spare_part_attachments"
                                "(part_id, filename, original_filename, created_at) "
                                "VALUES (?, ?, ?, ?)",
                                (part_id, filename, original_filename, data["updated_at"]),
                            )
                    first_image = db.execute(
                        "SELECT filename FROM spare_part_images WHERE part_id = ? ORDER BY id LIMIT 1",
                        (part_id,),
                    ).fetchone()
                    db.execute(
                        "UPDATE spare_parts SET image = ? WHERE id = ?",
                        (first_image["filename"] if first_image else None, part_id),
                    )
                for image in removed_images:
                    delete_image(app.config["UPLOAD_DIR"], image["filename"])
                for attachment in removed_attachments:
                    delete_image(app.config["UPLOAD_DIR"], attachment["filename"])
                log("update_part" if part else "create_part",
                    f"{'Zaktualizowano' if part else 'Dodano'} część „{name}” (stan {data['quantity']:g}).", part_id)
                flash("Część została zapisana.", "success")
                return redirect(url_for(
                    "parts_list", machine_id=redirect_machine_id or primary_machine_id
                ))
            except ValueError as exc:
                for filename, _, _ in new_files:
                    delete_image(app.config["UPLOAD_DIR"], filename)
                flash(str(exc), "error")
            except sqlite3.Error:
                for filename, _, _ in new_files:
                    delete_image(app.config["UPLOAD_DIR"], filename)
                raise
        machines = db.execute(
            "SELECT id, name, machine_type, serial_number FROM machines "
            "ORDER BY name COLLATE NOCASE"
        ).fetchall()
        images = image_rows(db, part["id"]) if part else []
        attachments = attachment_rows(db, part["id"]) if part else []
        return render_template("part_form.html", part=part, values=values, machines=machines,
                               selected_machine_ids=selected_machine_ids, images=images,
                               attachments=attachments)

    @app.route("/parts/new", methods=["GET", "POST"])
    def part_new():
        require("can_create_records")
        return part_form(None, request.args.get("machine_id", type=int) or 0)

    @app.route("/parts/<int:part_id>/edit", methods=["GET", "POST"])
    def part_edit(part_id: int):
        require("can_edit_records")
        part = part_or_404(part_id)
        return part_form(part, part["machine_id"])

    @app.route("/parts/<int:part_id>/copy", methods=["GET", "POST"])
    def part_copy(part_id: int):
        require("can_create_records")
        part = part_or_404(part_id)
        db = get_db()
        machines = db.execute(
            "SELECT id, name, machine_type, serial_number FROM machines "
            "ORDER BY name COLLATE NOCASE"
        ).fetchall()
        assigned_machine_ids = {
            row["machine_id"] for row in db.execute(
                "SELECT machine_id FROM spare_part_machines WHERE part_id = ?", (part_id,)
            )
        }
        assigned_machine_ids.add(part["machine_id"])
        selected_machine_ids = set(assigned_machine_ids)
        if request.method == "POST":
            if "machine_assignments" in request.form:
                raw_machine_ids = request.form.getlist("machine_ids")
                try:
                    selected_machine_ids = list(dict.fromkeys(int(raw_id) for raw_id in raw_machine_ids))
                except ValueError:
                    flash("Nieprawidłowe przypisanie maszyny.", "error")
                    return render_template(
                        "part_copy.html", part=part, machines=machines,
                        selected_machine_ids=selected_machine_ids,
                    ), 400
                if not selected_machine_ids or any(machine_id <= 0 for machine_id in selected_machine_ids):
                    flash("Przypisz część co najmniej do jednej maszyny.", "error")
                    return render_template(
                        "part_copy.html", part=part, machines=machines,
                        selected_machine_ids=selected_machine_ids,
                    ), 400
                placeholders = ", ".join("?" for _ in selected_machine_ids)
                selected_machine_id_set = set(selected_machine_ids)
                valid_machine_ids = {
                    row["id"] for row in db.execute(
                        f"SELECT id FROM machines WHERE id IN ({placeholders})",
                        selected_machine_ids,
                    )
                }
                if valid_machine_ids != selected_machine_id_set:
                    flash("Wybierz istniejące maszyny.", "error")
                    return render_template(
                        "part_copy.html", part=part, machines=machines,
                        selected_machine_ids=selected_machine_ids,
                    ), 400

                primary_machine_id = (
                    part["machine_id"]
                    if part["machine_id"] in selected_machine_id_set
                    else selected_machine_ids[0]
                )
                with db:
                    db.execute(
                        "UPDATE spare_parts SET machine_id = ? WHERE id = ?",
                        (primary_machine_id, part_id),
                    )
                    db.execute("DELETE FROM spare_part_machines WHERE part_id = ?", (part_id,))
                    db.executemany(
                        "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
                        [(part_id, machine_id) for machine_id in selected_machine_ids],
                    )
                machine_names = [
                    machine["name"] for machine in machines
                    if machine["id"] in selected_machine_ids
                ]
                log(
                    "assign_part",
                    f"Zaktualizowano przypisania części „{part['name']}”: {', '.join(machine_names)}.",
                    part_id,
                )
                flash("Przypisania części zostały zapisane.", "success")
                added_machine_ids = selected_machine_id_set - assigned_machine_ids
                redirect_machine_id = next(
                    (machine_id for machine_id in selected_machine_ids if machine_id in added_machine_ids),
                    primary_machine_id,
                )
                return redirect(url_for("parts_list", machine_id=redirect_machine_id))

            target_id = request.form.get("machine_id", type=int)
            target = db.execute("SELECT * FROM machines WHERE id = ?", (target_id,)).fetchone()
            if target is None or target_id in assigned_machine_ids:
                flash("Wybierz maszynę, do której ta część nie jest jeszcze przypisana.", "error")
                return render_template(
                    "part_copy.html", part=part, machines=machines,
                    selected_machine_ids=selected_machine_ids,
                ), 400

            with db:
                db.execute(
                    "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
                    (part_id, target_id),
                )
            log("assign_part", f"Przypisano część „{part['name']}” do maszyny „{target['name']}”.", part_id)
            flash("Część została przypisana.", "success")
            return redirect(url_for("parts_list", machine_id=target_id))

        return render_template(
            "part_copy.html", part=part, machines=machines,
            selected_machine_ids=selected_machine_ids,
        )

    @app.route("/parts/<int:part_id>/stock", methods=["POST"])
    def part_stock(part_id: int):
        require("can_edit_records")
        part = part_or_404(part_id)
        db = get_db()
        try:
            amount = _number(request.form.get("amount") or 1, "Ilość")
            sign = -1 if request.form.get("direction") == "-" else 1
            with db:
                _change_stock(db, part_id, sign * amount)
            log("adjust_part_stock",
                f"Korekta stanu „{part['name']}”: {'-' if sign < 0 else '+'}{amount:g} {part['unit']}.", part_id)
            for warning in g.pop("part_warnings", []):
                flash(warning, "info")
        except ValueError as exc:
            flash(str(exc), "error")
        return redirect(url_for("parts_list", machine_id=part["machine_id"]))

    @app.route("/parts/<int:part_id>/delete", methods=["POST"])
    def part_delete(part_id: int):
        require("can_delete_records")
        part = part_or_404(part_id)
        db = get_db()
        images = image_rows(db, part_id)
        attachments = attachment_rows(db, part_id)
        with db:
            db.execute("UPDATE record_parts SET part_id = NULL WHERE part_id = ?", (part_id,))
            db.execute("DELETE FROM spare_part_machines WHERE part_id = ?", (part_id,))
            db.execute("DELETE FROM spare_part_images WHERE part_id = ?", (part_id,))
            db.execute("DELETE FROM spare_parts WHERE id = ?", (part_id,))
        for image in images:
            delete_image(app.config["UPLOAD_DIR"], image["filename"])
        for attachment in attachments:
            delete_image(app.config["UPLOAD_DIR"], attachment["filename"])
        delete_image(app.config["UPLOAD_DIR"], part["image"])
        log("delete_part", f"Usunięto część „{part['name']}”.", part_id)
        flash("Część została usunięta.", "success")
        return redirect(url_for("parts_list", machine_id=part["machine_id"]))

    @app.route("/parts/<int:part_id>/image")
    def part_image(part_id: int):
        require_parts_access()
        part = part_or_404(part_id)
        first_image = get_db().execute(
            "SELECT filename FROM spare_part_images WHERE part_id = ? ORDER BY id LIMIT 1",
            (part_id,),
        ).fetchone()
        filename = first_image["filename"] if first_image else part["image"]
        if not filename:
            abort(404)
        return send_from_directory(_image_dir(app.config["UPLOAD_DIR"]).resolve(), filename)

    @app.route("/parts/<int:part_id>/image/<int:image_id>")
    def part_image_by_id(part_id: int, image_id: int):
        require_parts_access()
        image = get_db().execute(
            "SELECT filename FROM spare_part_images WHERE id = ? AND part_id = ?",
            (image_id, part_id),
        ).fetchone()
        if image is None:
            abort(404)
        return send_from_directory(_image_dir(app.config["UPLOAD_DIR"]).resolve(), image["filename"])

    @app.route("/parts/<int:part_id>/file/<int:file_id>")
    def part_attachment(part_id: int, file_id: int):
        require_parts_access()
        attachment = get_db().execute(
            "SELECT filename, original_filename FROM spare_part_attachments "
            "WHERE id = ? AND part_id = ?",
            (file_id, part_id),
        ).fetchone()
        if attachment is None:
            abort(404)
        response = send_from_directory(
            _image_dir(app.config["UPLOAD_DIR"]).resolve(),
            attachment["filename"],
            as_attachment=True,
            download_name=attachment["original_filename"],
            mimetype="application/octet-stream",
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.route("/api/parts/<int:part_id>/files/<int:file_id>", methods=["DELETE"])
    def delete_part_attachment_api(part_id: int, file_id: int):
        require("can_edit_records")
        part = part_or_404(part_id)
        db = get_db()
        attachment = db.execute(
            "SELECT id, filename, original_filename FROM spare_part_attachments "
            "WHERE id = ? AND part_id = ?",
            (file_id, part_id),
        ).fetchone()
        if attachment is None:
            abort(404)
        with db:
            db.execute(
                "DELETE FROM spare_part_attachments WHERE id = ? AND part_id = ?",
                (file_id, part_id),
            )
            db.execute("UPDATE spare_parts SET updated_at = ? WHERE id = ?", (_now(), part_id))
        delete_image(app.config["UPLOAD_DIR"], attachment["filename"])
        log("update_part", f"Usunięto plik części „{part['name']}”.", part_id)
        return jsonify({"deleted": True, "file_id": file_id})

    @app.route("/api/parts/<int:part_id>/images/<int:image_id>", methods=["DELETE"])
    def delete_part_image_api(part_id: int, image_id: int):
        require("can_edit_records")
        part = part_or_404(part_id)
        db = get_db()
        image = db.execute(
            "SELECT id, filename FROM spare_part_images WHERE id = ? AND part_id = ?",
            (image_id, part_id),
        ).fetchone()
        if image is None:
            abort(404)
        with db:
            db.execute(
                "DELETE FROM spare_part_images WHERE id = ? AND part_id = ?",
                (image_id, part_id),
            )
            first_image = db.execute(
                "SELECT filename FROM spare_part_images WHERE part_id = ? ORDER BY id LIMIT 1",
                (part_id,),
            ).fetchone()
            db.execute(
                "UPDATE spare_parts SET image = ?, updated_at = ? WHERE id = ?",
                (first_image["filename"] if first_image else None, _now(), part_id),
            )
        delete_image(app.config["UPLOAD_DIR"], image["filename"])
        log("update_part", f"Usunięto zdjęcie części „{part['name']}”.", part_id)
        return jsonify({"deleted": True, "image_id": image_id})

    @app.route("/api/parts")
    def parts_api():
        """Katalog do wyboru w rekordzie; części wskazanej maszyny na początku."""
        require_parts_access()
        key = tuple(request.args.get(k, "").strip() for k in ("machine_name", "machine_type", "serial_number"))
        rows = get_db().execute(
            """
            SELECT p.id, p.name, p.sku, p.quantity, p.min_quantity, p.unit,
                   m.name AS machine_name,
                   EXISTS (
                       SELECT 1
                       FROM spare_part_machines pm
                       JOIN machines assigned ON assigned.id = pm.machine_id
                       WHERE pm.part_id = p.id
                         AND assigned.name = ? AND assigned.machine_type = ?
                         AND assigned.serial_number = ?
                   ) AS own
            FROM spare_parts p JOIN machines m ON m.id = p.machine_id
            ORDER BY own DESC, m.name COLLATE NOCASE, p.name COLLATE NOCASE
            """, (*key,)).fetchall()
        return jsonify([dict(row) for row in rows])

    @app.route("/api/parts/duplicates")
    def parts_duplicates_api():
        """Find existing catalog entries with the same normalized name or SKU."""
        require_parts_access()
        name_key = _part_match_key(request.args.get("name", ""))
        sku_key = _part_match_key(request.args.get("sku", ""))
        if not name_key and not sku_key:
            return jsonify([])

        candidates = get_db().execute(
            """
            SELECT p.id, p.name, p.sku, p.quantity, p.unit,
                   GROUP_CONCAT(DISTINCT m.name) AS machine_names
            FROM spare_parts p
            JOIN spare_part_machines pm ON pm.part_id = p.id
            JOIN machines m ON m.id = pm.machine_id
            GROUP BY p.id
            ORDER BY p.name COLLATE NOCASE
            """
        ).fetchall()
        matches = [
            dict(row)
            for row in candidates
            if (name_key and _part_match_key(row["name"]) == name_key)
            or (sku_key and _part_match_key(row["sku"] or "") == sku_key)
        ]
        return jsonify(matches)
