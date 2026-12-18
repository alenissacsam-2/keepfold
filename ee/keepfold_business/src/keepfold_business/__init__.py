"""Keepfold Business: the team server (Keepfold Business License). The MIT core never imports it."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("keepfold-business")
except PackageNotFoundError:  # run from a source tree that is not installed
    __version__ = "0.10.0"
