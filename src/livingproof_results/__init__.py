# SPDX-License-Identifier: Apache-2.0
"""Canonical results folder storage and CLI for Living Proof Labs."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("livingproof-results")
except PackageNotFoundError:
    __version__ = "0.1.dev0"
