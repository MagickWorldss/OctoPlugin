__plugin_name__ = "Лавка"
__plugin_pythoncompat__ = ">=3.7,<4"


def __getattr__(name):
    if name == "__plugin_implementation__":
        from octoprint_lavka.plugin import LavkaPlugin

        value = LavkaPlugin()
        globals()[name] = value
        return value
    raise AttributeError(name)
