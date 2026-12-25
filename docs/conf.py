"""Sphinx configuration."""

from importlib.metadata import version as package_version

project = "Paper Monitor"
author = "Enrico Saccon"
release = package_version("paper-monitor")

extensions = [
    "sphinx.ext.apidoc",
    "sphinx.ext.autodoc",
    "sphinx.ext.intersphinx",
    "sphinx.ext.napoleon",
    "sphinx.ext.viewcode",
]

# API pages are regenerated from the package on every build.
apidoc_modules = [
    {"path": "../src/paper_monitor", "destination": "api", "separate_modules": True},
]
# Document re-exported names once, in the module that defines them.
autodoc_default_options = {"ignore-module-all": True}

napoleon_google_docstring = False
# Avoids duplicate entries for dataclass fields listed under "Attributes".
napoleon_use_ivar = True

intersphinx_mapping = {"python": ("https://docs.python.org/3", None)}

exclude_patterns = ["_build"]
html_theme = "alabaster"
