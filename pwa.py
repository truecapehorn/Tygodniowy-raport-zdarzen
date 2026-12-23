"""Mobilna PWA do dodawania części zamiennych (/mobile/parts)."""
import io
import sqlite3

from flask import abort, jsonify, render_template, request, send_file, send_from_directory
from openpyxl import Workbook

from parts import SPARE_PART_EXPORT_COLUMNS, _header_key, _now, _number, delete_image, save_image

TEXT = ("name", "sku", "category", "unit", "location", "notes")


def register(app, get_db, has_permission, log_activity):
    def can_add():
        return bool(app.config.get("TESTING")) or has_permission("can_create_records")

    def can_access_parts():
        return bool(app.config.get("TESTING")) or any(
            has_permission(permission)
            for permission in (
                "can_view_records",
                "can_create_records",
                "can_edit_records",
                "can_delete_records",
            )
        )

    def require_parts_access():
        if not can_access_parts():
            abort(403)

    def clean(form):
        data = {key: str(form.get(key) or "").strip() or None for key in TEXT}
        if not data["name"]:
            raise ValueError("Nazwa części jest wymagana.")
        data["unit"] = data["unit"] or "szt."
        data["quantity"] = _number(form.get("quantity"), "Ilość na stanie")
        data["min_quantity"] = _number(form.get("min_quantity"), "Ilość minimalna")
        data["unit_cost"] = _number(form.get("unit_cost"), "Koszt jednostkowy", optional=True)
        machine = get_db().execute("SELECT * FROM machines WHERE id = ?", (form.get("machine_id"),)).fetchone()
        if machine is None:
            raise ValueError("Wybierz maszynę.")
        return machine, data

    @app.route("/mobile/parts")
    def mobile_parts():
        require_parts_access()
        return render_template("mobile_parts.html", can_add=can_add())

    @app.route("/mobile/<any('sw.js','manifest.webmanifest'):name>")
    def mobile_asset(name):
        return send_from_directory(app.static_folder + "/pwa", name, max_age=0)

    @app.route("/mobile/api/machines")
    def mobile_machines():
        require_parts_access()
        rows = get_db().execute("SELECT id, name, machine_type, serial_number FROM machines "
                                "ORDER BY name COLLATE NOCASE")
        return jsonify([dict(row) for row in rows])

    @app.route("/mobile/api/parts", methods=["POST"])
    def mobile_add():
        if not can_add() or request.headers.get("X-PWA") != "1":
            abort(403)
        db = get_db()
        # client_id chroni przed duplikatem, gdy telefon ponawia wysyłkę.
        db.execute("CREATE TABLE IF NOT EXISTS mobile_uploads(client_id TEXT PRIMARY KEY, part_id INTEGER)")
        client_id = request.form.get("client_id", "")
        if not client_id:
            abort(400)
        if db.execute("SELECT 1 FROM mobile_uploads WHERE client_id = ?", (client_id,)).fetchone():
            return jsonify(ok=True)
        filename = None
        try:
            machine, data = clean(request.form)
            field = "sku" if data["sku"] else "name"
            for row in db.execute(
                """
                SELECT p.name, p.sku FROM spare_parts p
                JOIN spare_part_machines pm ON pm.part_id = p.id
                WHERE pm.machine_id = ?
                """,
                (machine["id"],),
            ):
                if _header_key(row[field] or "") == _header_key(data[field]):
                    raise ValueError("Ta część już istnieje dla wybranej maszyny.")
            photo = request.files.get("photo")
            stamp = _now()
            data.update(machine_id=machine["id"], image=None, created_at=stamp, updated_at=stamp)
            with db:
                part_id = db.execute(
                    f"INSERT INTO spare_parts({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                    list(data.values())).lastrowid
                db.execute(
                    "INSERT INTO spare_part_machines(part_id, machine_id) VALUES (?, ?)",
                    (part_id, machine["id"]),
                )
                if photo and photo.filename:
                    filename = save_image(
                        photo, app.config["UPLOAD_DIR"],
                        app.config.get("MAX_CONTENT_LENGTH"), part_id,
                    )
                    db.execute("UPDATE spare_parts SET image = ? WHERE id = ?", (filename, part_id))
                    db.execute("INSERT INTO spare_part_images(part_id, filename, created_at) VALUES (?, ?, ?)",
                               (part_id, filename, stamp))
                db.execute("INSERT INTO mobile_uploads VALUES (?, ?)", (client_id, part_id))
        except (ValueError, sqlite3.Error) as exc:
            delete_image(app.config["UPLOAD_DIR"], filename)
            return jsonify(error=str(exc)), 400
        log_activity("mobile_add_part", f"Dodano część z telefonu: {data['name']}",
                     target_type="spare_part", target_id=part_id)
        return jsonify(ok=True)

    @app.route("/mobile/api/export", methods=["POST"])
    def mobile_export():
        if not can_add():
            abort(403)
        book = Workbook()
        sheet = book.active
        sheet.title = "CZĘŚCI ZAMIENNE"
        sheet.append(SPARE_PART_EXPORT_COLUMNS)
        try:
            for item in (request.get_json(silent=True) or []):
                m, d = clean(item)
                sheet.append([m["name"], m["machine_type"], m["serial_number"], d["name"], d["sku"],
                              d["category"], d["quantity"], d["min_quantity"], d["unit"],
                              d["unit_cost"], d["location"], d["notes"], None])
                for cell in sheet[sheet.max_row]:
                    if isinstance(cell.value, str):
                        cell.data_type = "s"  # tekst z OCR nigdy jako formuła
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        output = io.BytesIO()
        book.save(output)
        output.seek(0)
        return send_file(output, as_attachment=True, download_name="czesci_zamienne.xlsx")
