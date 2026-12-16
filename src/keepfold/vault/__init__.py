"""Vault parsing and safe writes: lock, atomic replace, ID and path checks, secret scan.

This is the only package that touches vault files (CLAUDE.md). The code lives in the
submodules below. Callers and tests keep using `keepfold.vault.X`: reading X gives the owner
module's value, and setting or deleting X changes the owner module (`keepfold.pkgforward`), so a
patch on `keepfold.vault` reaches the code that reads the name.
"""

import logging
import os  # noqa: F401  tests patch vault.os, vault.time, vault.socket, vault.subprocess, vault.sys
import socket  # noqa: F401
import subprocess  # noqa: F401
import sys  # noqa: F401
import time  # noqa: F401

from keepfold import pkgforward, vault_format  # noqa: F401
from keepfold.secret_rules import SECRET_RES  # noqa: F401  tests read vault.SECRET_RES

from . import (
    errors,
    frontmatter,
    handle,
    lockfile,
    note,
    paths,
    reading,
    schema,
    secret_scan,
    writing,
)

log = logging.getLogger(__name__)

_MODULES = (
    errors,
    schema,
    note,
    secret_scan,
    frontmatter,
    paths,
    reading,
    lockfile,
    writing,
    handle,
)
pkgforward.install(__name__, _MODULES)
