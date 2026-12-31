"""Scrap Mechanic shader cache extraction and reconstruction."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("scrap-mechanic-shader-toolchain")
except PackageNotFoundError:
    __version__ = "unknown"  # Source tree on PYTHONPATH without an installed distribution.
