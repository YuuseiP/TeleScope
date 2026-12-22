"""Layered TeleScope backend package."""

from typing import Any

__all__ = ["app", "create_app"]


def __getattr__(name: str) -> Any:
    # Loading the API pulls in FastAPI, which archive-only users such as the CLI do
    # not need. ``app`` itself is created by ``telescope_core.api`` on first access.
    if name in __all__:
        from . import api

        return getattr(api, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
