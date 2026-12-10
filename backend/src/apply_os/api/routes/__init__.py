"""Focused route modules mounted by :func:`apply_os.api.main.create_app`."""

from __future__ import annotations

from . import agent, analytics, discovery, jobs, stream, vault

__all__ = ["agent", "analytics", "discovery", "jobs", "stream", "vault"]
