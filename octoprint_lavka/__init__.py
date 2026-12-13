import octoprint.plugin


class LavkaPlugin(
    octoprint.plugin.StartupPlugin,
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
):
    def get_template_configs(self):
        return [dict(type="tab", name="Лавка", custom_bindings=True)]

    def get_assets(self):
        return dict(js=["js/lavka.js"], css=["css/lavka.css"])

    def is_template_autoescaped(self):
        return True

    def on_after_startup(self):
        self._logger.info("Лавка 0.1.0: вкладка с камерой и состоянием печати")


__plugin_name__ = "Лавка"
__plugin_pythoncompat__ = ">=3.7,<4"
__plugin_implementation__ = LavkaPlugin()
