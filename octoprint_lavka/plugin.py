import octoprint.plugin
from octoprint.events import Events

from octoprint_lavka.queue import (
    clean_name,
    finish_print,
    for_owner,
    mark_printing,
    match_print,
    write_display_name,
)


class LavkaPlugin(
    octoprint.plugin.StartupPlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.SimpleApiPlugin,
    octoprint.plugin.EventHandlerPlugin,
):
    def get_settings_defaults(self):
        return dict(display_name="Лавка")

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

    def on_settings_save(self, data):
        if "display_name" in data:
            data["display_name"] = clean_name(data.get("display_name"))
        octoprint.plugin.SettingsPlugin.on_settings_save(self, data)
        write_display_name(self._display_name())

    def on_after_startup(self):
        write_display_name(self._display_name())
        self._logger.info("Лавка 0.2.0, название: %s", self._display_name())

    def on_api_get(self, request):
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
        mark_printing(data.get("id"), print_name)

    def on_event(self, event, payload):
        name = (payload or {}).get("name") or ""
        if event == Events.PRINT_STARTED:
            match_print(name)
        elif event == Events.PRINT_DONE:
            finish_print(name, "done")
        elif event in (Events.PRINT_FAILED, Events.PRINT_CANCELLED):
            finish_print(name, "new")
