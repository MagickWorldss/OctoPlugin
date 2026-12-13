import os

import octoprint.plugin
from octoprint.events import Events

import flask

from octoprint_lavka.pricing import (
    DEFAULT_EURO_PER_STAR,
    DEFAULT_LABOR_PER_GRAM,
    DEFAULT_LABOR_PER_HOUR,
    DEFAULT_SHIPPING_TEXT,
    DEFAULT_SPOOLS_TEXT,
    gcode_grams_hours_from_path,
    normalize_rate,
)
from octoprint_lavka.queue import (
    advance_order,
    apply_exact_pricing,
    clean_name,
    finish_print,
    for_owner,
    mark_printing,
    find_order,
    find_printing_order,
    match_print,
    remember_print_time,
    order_ref,
    orders_awaiting_exact,
    push_event,
    write_bot_username,
    write_display_name,
    parse_stars_price,
    write_materials,
    write_owner_user_id,
    data_dir,
    write_public_status,
    write_stars_price,
)
from octoprint_lavka.showcase import add_item, delete_item, media_file, public_items

_STATE_LABELS = {
    "Operational": "Ready",
    "Printing": "Printing",
    "Paused": "Paused",
    "Cancelling": "Cancelling",
    "Error": "Error",
    "Offline": "Offline",
    "Connecting": "Connecting",
}


def _read_owner_default():
    path = "/opt/stacks/secretutka/.env"
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("OWNER_USER_ID="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def _telegram_env_path():
    if os.path.isdir("/octoprint"):
        return "/octoprint/lavka-data/telegram.env"
    return "/opt/stacks/octoprint/lavka-data/telegram.env"


class LavkaPlugin(
    octoprint.plugin.StartupPlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.SimpleApiPlugin,
    octoprint.plugin.EventHandlerPlugin,
    octoprint.plugin.ProgressPlugin,
    octoprint.plugin.BlueprintPlugin,
):
    def get_settings_defaults(self):
        return dict(
            display_name="Лавка",
            bot_username="",
            plastics_text=DEFAULT_SPOOLS_TEXT,
            colors_text="белый\nчёрный\nсерый\nкрасный\nсиний",
            shipping_note="Сумма доставки берётся из тарифа в момент заказа и в этом заказе больше не меняется.",
            shipping_tariffs=DEFAULT_SHIPPING_TEXT,
            fill_factor=0.20,
            euro_per_gram=0.05,
            labor_per_gram=DEFAULT_LABOR_PER_GRAM,
            labor_per_hour=DEFAULT_LABOR_PER_HOUR,
            minimum_eur=0.0,
            euro_per_star=DEFAULT_EURO_PER_STAR,
            pay_url="",
            telegram_bot_token="",
            owner_user_id=_read_owner_default(),
            stars_price=0,
            ui_language="en",
            show_navbar_tab=True,
        )

    def _display_name(self):
        return clean_name(self._settings.get(["display_name"]))

    def get_template_configs(self):
        return [
            dict(type="tab", name=self._display_name(), custom_bindings=True),
            dict(type="settings", custom_bindings=False),
        ]

    def get_assets(self):
        return dict(js=["js/lavka.js"], css=["css/lavka.css"])

    def is_template_autoescaped(self):
        return True

    def _sync_files(self):
        write_display_name(self._display_name())
        write_bot_username(self._settings.get(["bot_username"]))
        write_materials(
            self._settings.get(["plastics_text"]),
            self._settings.get(["colors_text"]),
            self._settings.get(["shipping_note"]),
            shipping_text=self._settings.get(["shipping_tariffs"]),
            rates={
                "fill_factor": self._settings.get(["fill_factor"]),
                "euro_per_gram": self._settings.get(["euro_per_gram"]),
                "labor_per_gram": self._settings.get(["labor_per_gram"]),
                "labor_per_hour": self._settings.get(["labor_per_hour"]),
                "minimum_eur": self._settings.get(["minimum_eur"]),
                "euro_per_star": self._settings.get(["euro_per_star"]),
            },
        )
        owner = (self._settings.get(["owner_user_id"]) or _read_owner_default()).strip()
        if owner:
            write_owner_user_id(owner)
        write_stars_price(parse_stars_price(self._settings.get(["stars_price"])))
        pay_url = str(self._settings.get(["pay_url"]) or "").strip()
        if pay_url and not pay_url.startswith("https://"):
            pay_url = ""
        pay_path = os.path.join(data_dir(), "pay_url.txt")
        with open(pay_path, "w", encoding="utf-8") as handle:
            handle.write(pay_url)
        os.chmod(pay_path, 0o644)
        token = (self._settings.get(["telegram_bot_token"]) or "").strip()
        if token:
            path = _telegram_env_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("LAVKA_TELEGRAM_TOKEN=%s\n" % token)
            os.chmod(path, 0o600)
        lang = str(self._settings.get(["ui_language"]) or "en").strip().lower()
        if lang not in ("en", "lt", "ru"):
            lang = "en"
        lang_path = os.path.join(data_dir(), "language.txt")
        with open(lang_path, "w", encoding="utf-8") as handle:
            handle.write(lang + "\n")
        os.chmod(lang_path, 0o644)

    def on_settings_save(self, data):
        if "display_name" in data:
            data["display_name"] = clean_name(data.get("display_name"))
        if "stars_price" in data:
            data["stars_price"] = parse_stars_price(data.get("stars_price"))
        for key in (
            "fill_factor",
            "euro_per_gram",
            "labor_per_gram",
            "labor_per_hour",
            "minimum_eur",
            "euro_per_star",
        ):
            if key in data:
                data[key] = normalize_rate(key, data.get(key))
        octoprint.plugin.SettingsPlugin.on_settings_save(self, data)
        self._sync_files()

    def _refresh_public_status(self):
        try:
            state = self._printer.get_state_id() or ""
            state_string = self._printer.get_state_string() or state
            current = self._printer.get_current_data() or {}
            completion = (current.get("progress") or {}).get("completion") or 0
            state_key = state[:1].upper() + state[1:].lower() if state else ""
            printing = state.lower() in ("printing", "paused")
            payload = {
                "state": state or "offline",
                "state_label": _STATE_LABELS.get(state_key, state_string or "—"),
                "progress": round(float(completion), 1),
                "printing": printing,
                "can_copy": bool(printing and find_printing_order()),
            }
            write_public_status(payload)
        except Exception:
            self._logger.exception("public_status")

    def on_after_startup(self):
        try:
            if float(self._settings.get(["euro_per_star"]) or 0) <= 0:
                self._settings.set(["euro_per_star"], DEFAULT_EURO_PER_STAR)
                self._settings.save()
        except (TypeError, ValueError):
            self._settings.set(["euro_per_star"], DEFAULT_EURO_PER_STAR)
            self._settings.save()
        self._sync_files()
        self._refresh_public_status()
        try:
            from octoprint_lavka.queue import sync_known_slices

            sync_known_slices()
        except Exception:
            self._logger.exception("slice time")
        self._logger.info("Lavka 0.6.3, name: %s", self._display_name())

    def on_print_progress(self, storage, path, progress):
        self._refresh_public_status()

    def is_blueprint_csrf_protected(self):
        return True

    @octoprint.plugin.BlueprintPlugin.route("/showcase", methods=["POST"])
    def upload_showcase(self):
        from octoprint.server.util.flask import restricted_access

        @restricted_access
        def _gate():
            return None

        gate = _gate()
        if gate is not None:
            return gate
        photo = flask.request.files.get("photo")
        model = flask.request.files.get("model")
        try:
            item = add_item(
                flask.request.form.get("title", ""),
                flask.request.form.get("price", ""),
                flask.request.form.get("note", ""),
                photo.read() if photo else b"",
                photo.filename if photo else "",
                model.read() if model and model.filename else b"",
                model.filename if model else "",
            )
        except ValueError as exc:
            return flask.jsonify(ok=False, error=str(exc)), 400
        return flask.jsonify(ok=True, id=item.get("id"), title=item.get("title"))

    @octoprint.plugin.BlueprintPlugin.route("/media/<item_id>", methods=["GET"])
    def printed_media(self, item_id):
        from octoprint.server.util.flask import restricted_access

        @restricted_access
        def _gate():
            return None

        gate = _gate()
        if gate is not None:
            return gate
        path = media_file(item_id)
        if not path:
            return flask.abort(404)
        return flask.send_file(path)

    @octoprint.plugin.BlueprintPlugin.route("/orderfile/<order_id>", methods=["GET"])
    def order_file(self, order_id):
        from octoprint.server.util.flask import restricted_access

        @restricted_access
        def _gate():
            return None

        gate = _gate()
        if gate is not None:
            return gate
        order = find_order(order_id) or {}
        stored = os.path.basename(order.get("stored_name") or "")
        path = os.path.join(data_dir(), "uploads", stored) if stored else ""
        if not path or not os.path.isfile(path):
            return flask.abort(404)
        return flask.send_file(path, as_attachment=True, download_name=order.get("original_name") or stored)

    def is_api_protected(self):
        return True

    def on_api_get(self, request):
        self._refresh_public_status()
        return dict(orders=for_owner(), printed=public_items())

    def get_api_commands(self):
        return dict(mark=["id"], paid=["id"], ship=["id"], deliver=["id"], delete_printed=["id"], arrived=["id"])

    def on_api_command(self, command, data):
        if command == "arrived":
            order = find_order((data or {}).get("id")) or {}
            name = order.get("octo_name") or order.get("original_name") or ""
            if name:
                self._plugin_manager.send_plugin_message(
                    self._identifier,
                    {"type": "order", "text": "File to print: %s. It is in Files." % name},
                )
            return
        if command == "delete_printed":
            delete_item((data or {}).get("id"))
            return
        if command == "mark":
            print_name = "вручную"
            try:
                current = self._printer.get_current_job() or {}
                fileinfo = current.get("file") or {}
                print_name = fileinfo.get("name") or print_name
            except Exception:
                self._logger.exception("Не удалось прочитать текущий файл")
            order = mark_printing(data.get("id"), print_name)
            if order:
                push_event("order_printing", self._event_payload(print_name, order))
            return
        step = {"paid": "paid", "ship": "shipped", "deliver": "delivered"}.get(command)
        if not step:
            return
        order = advance_order(data.get("id"), step)
        if order:
            push_event("order_" + step, self._event_payload("", order))

    def _event_payload(self, name, order):
        order = order or {}
        return {
            "name": os.path.basename(name or ""),
            "order_id": order.get("id"),
            "number": order_ref(order),
            "telegram": order.get("telegram") or "",
            "chat_id": order.get("chat_id") or "",
        }

    def _apply_matching_gcode(self, storage, path):
        if not path:
            return
        comment_grams = None
        comment_hours = None
        volume = None
        analysis_hours = None
        try:
            meta = self._file_manager.get_metadata(storage, path) or {}
            analysis = meta.get("analysis") or {}
            seconds = analysis.get("estimatedPrintTime")
            if seconds:
                analysis_hours = float(seconds) / 3600.0
            filament = analysis.get("filament") or {}
            if isinstance(filament, dict):
                total = 0.0
                saw = False
                for tool in filament.values():
                    if isinstance(tool, dict) and tool.get("volume") is not None:
                        total += float(tool["volume"])
                        saw = True
                if saw and total > 0:
                    volume = total
        except Exception:
            self._logger.exception("разбор нарезки")
        try:
            disk = self._file_manager.path_on_disk(storage, path)
            file_grams, file_hours = gcode_grams_hours_from_path(disk)
            if file_grams:
                comment_grams = file_grams
            if file_hours:
                comment_hours = file_hours
        except Exception:
            self._logger.exception("комментарии нарезки")
        hours = comment_hours or analysis_hours
        if not hours or hours <= 0:
            return
        for order in orders_awaiting_exact(path):
            remember_print_time(order.get("id"), hours)
            grams = comment_grams
            if not grams and volume is not None and order.get("density"):
                try:
                    grams = float(volume) * float(order["density"])
                except (TypeError, ValueError):
                    grams = None
            if not grams or grams <= 0:
                continue
            apply_exact_pricing(order.get("id"), grams, hours)

    def on_event(self, event, payload):
        name = (payload or {}).get("name") or ""
        path = (payload or {}).get("path") or name
        origin = (payload or {}).get("origin") or "local"
        self._refresh_public_status()
        meta_event = getattr(Events, "METADATA_ANALYSIS_FINISHED", None)
        if event == Events.PRINT_STARTED or (meta_event and event == meta_event):
            try:
                self._apply_matching_gcode(origin, path)
            except Exception:
                self._logger.exception("точная цена")
        if event == Events.PRINT_STARTED:
            order = match_print(name)
            push_event("print_started", self._event_payload(name, order))
        elif event == Events.PRINT_DONE:
            order = finish_print(name, "done")
            push_event("print_done", self._event_payload(name, order))
        elif event == Events.PRINT_FAILED:
            order = finish_print(name, "new")
            push_event("print_failed", self._event_payload(name, order))
        elif event == Events.PRINT_CANCELLED:
            order = finish_print(name, "new")
            push_event("print_cancelled", self._event_payload(name, order))
        elif event == Events.PRINT_PAUSED:
            push_event("print_paused", self._event_payload(name, find_printing_order()))
        elif event == Events.PRINT_RESUMED:
            push_event("print_resumed", self._event_payload(name, find_printing_order()))