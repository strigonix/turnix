"""Sphinx configuration for the Turnix backend."""

from turnix.app import VERSION

project = "Turnix"
release = VERSION
extensions = ["sphinx.ext.autodoc", "sphinx.ext.napoleon"]
autodoc_typehints = "description"
