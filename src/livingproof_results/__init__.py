# SPDX-License-Identifier: Apache-2.0
"""Canonical results folder storage and CLI for Living Proof Labs."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("livingproof-results")
except PackageNotFoundError:
    __version__ = "0.1.dev0"

from livingproof_results.store import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    Page,
    StoreUnavailableError,
)

__all__ = [
    "DEFAULT_PAGE_LIMIT",
    "MAX_PAGE_LIMIT",
    "Page",
    "StoreUnavailableError",
    "__version__",
]
