"""Opt-in experiment observer. No sink is installed by the application."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import re


_sink = ContextVar("office_trace_sink", default=None)
_scope = ContextVar("office_trace_scope", default={})


@contextmanager
def observe(sink):
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


@contextmanager
def scope(**fields):
    token = _scope.set({**_scope.get(), **fields})
    try:
        yield
    finally:
        _scope.reset(token)


def enabled():
    return _sink.get() is not None


def record(stage, event, **fields):
    sink = _sink.get()
    if sink is not None:
        sink({"at": datetime.now(timezone.utc).isoformat(), "stage": stage,
              "event": event, **_scope.get(), **fields})


def serp_previews(document):
    """Preserve only actual snippet fields; widget size/color are UI properties."""
    rows = []
    decoder = json.JSONDecoder()
    for match in re.finditer(r'"@light/ToggleWishlist"\s*:\s*\{', document):
        try:
            block, _ = decoder.raw_decode(document, match.end()-1)
        except ValueError:
            continue
        if not isinstance(block, dict):
            continue
        for widget in block.values():
            if not isinstance(widget, dict) or not widget.get("oskuId"):
                continue
            row = {key: widget.get(key) for key in ("oskuId", "skuId", "offerId", "businessId", "title", "picture", "price")}
            if row not in rows:
                rows.append(row)
    return rows
