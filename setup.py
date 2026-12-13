from setuptools import find_packages, setup

setup(
    name="OctoPrint-Lavka",
    version="0.6.2",
    description="Лавка: витрина печати, очередь заказов и уведомления",
    author="Smokier",
    author_email="195760507+MagickWorldss@users.noreply.github.com",
    url="https://github.com/MagickWorldss/OctoPlugin",
    license="AGPL-3.0-or-later",
    packages=find_packages(),
    include_package_data=True,
    package_data={
        "octoprint_lavka": [
            "templates/*",
            "static/js/*",
            "static/css/*",
        ]
    },
    entry_points={
        "octoprint.plugin": [
            "lavka = octoprint_lavka",
        ]
    },
    python_requires=">=3.7,<4",
)
