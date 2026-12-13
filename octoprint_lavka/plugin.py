import os

import octoprint.plugin
from octoprint.events import Events

from octoprint_lavka.queue import (
    clean_name,
    finish_print,
    for_owner,
    mark_printing,
    find_printing_order,
    match_print,
    push_event,
    write_bot_username,
    write_display_name,
    parse_stars_price,
    write_materials,
    write_owner_user_id,
    write_public_status,
    write_stars_price,
)

_STATE_LABELS = {
    "Operational": "Готов",
    "Printing": "Печать",
    "Paused": "Пауза",
    "Cancelling": "Отмена",
    "Error": "Ошибка",
    "Offline": "Оффлайн",
    "Connecting": "Подключение",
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
):
    def get_settings_defaults(self):
        return dict(
            display_name="Лавка",
            bot_username="",
            plastics_text="PLA\nPETG",
            colors_text="белый\nчёрный\nсерый\nкрасный\nсиний",
            shipping_note="Тарифы LP Express приблизительные, точную сумму уточним перед отправкой.",
            telegram_bot_token="",
            owner_user_id=_read_owner_default(),
            stars_price=0,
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
        )
        owner = (self._settings.get(["owner_user_id"]) or _read_owner_default()).strip()
        if owner:
            write_owner_user_id(owner)
        write_stars_price(parse_stars_price(self._settings.get(["stars_price"])))
        token = (self._settings.get(["telegram_bot_token"]) or "").strip()
        if token:
            path = _telegram_env_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("LAVKA_TELEGRAM_TOKEN=%s\n" % token)
            os.chmod(path, 0o600)

    def on_settings_save(self, data):
        if "display_name" in data:
            data["display_name"] = clean_name(data.get("display_name"))
        if "stars_price" in data:
            data["stars_price"] = parse_stars_price(data.get("stars_price"))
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
        self._sync_files()
        self._refresh_public_status()
        self._logger.info("Лавка 0.4.0, название: %s", self._display_name())

    def on_print_progress(self, storage, path, progress):
        self._refresh_public_status()

    def is_api_protected(self):
        return True

    def on_api_get(self, request):
        self._refresh_public_status()
        return dict(orders=for_owner())

    def get_api_commands(self):
        return dict(mark=["id"])

    def on_api_command(self, command, data):
        if command != "mark":
            return
        print_name = "вручную"
        try:
            current = self._printer.get_current_job() or {}
            fileinfo = current.get("file") or {}
            print_name = fileinfo.get("name") or print_name
        except Exception:
            self._logger.exception("Не удалось прочитать текущий файл")
        order = mark_printing(data.get("id"), print_name)
        if order:
            push_event("order_printing", {"order_id": order.get("id"), "telegram": order.get("telegram")})

    def _event_payload(self, name, order):
        order = order or {}
        return {
            "name": os.path.basename(name or ""),
            "order_id": order.get("id"),
            "telegram": order.get("telegram") or "",
            "chat_id": order.get("chat_id") or "",
        }

    def on_event(self, event, payload):
        name = (payload or {}).get("name") or ""
        self._refresh_public_status()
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