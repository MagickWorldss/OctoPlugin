__plugin_name__ = "Лавка"
__plugin_pythoncompat__ = ">=3.7,<4"
__plugin_version__ = "0.6.3"


def get_update_information(*args, **kwargs):
    return {
        "lavka": {
            "displayName": "Лавка",
            "displayVersion": __plugin_version__,
            "type": "github_release",
            "user": "MagickWorldss",
            "repo": "OctoPlugin",
            "current": __plugin_version__,
            "pip": "https://github.com/MagickWorldss/OctoPlugin/archive/{target_version}.zip",
        }
    }


__plugin_hooks__ = {
    "octoprint.plugin.softwareupdate.check_config": get_update_information,
}


def __getattr__(name):
    if name == "__plugin_implementation__":
        from octoprint_lavka.plugin import LavkaPlugin

        value = LavkaPlugin()
        globals()[name] = value
        return value
    raise AttributeError(name)
