from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import List

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .derive import derive
from .files import FILES

TEMPLATES = Path(__file__).resolve().parent.parent.parent / "templates"


@dataclass(frozen=True)
class Rendered:
    path: str
    perms: int
    content: bytes


def keyfile_string(value: str) -> str:
    """Escape a value for a NetworkManager keyfile (GLib key file syntax).

    GLib strips unescaped leading and trailing spaces, so every space is written as \\s.
    """
    return value.replace("\\", "\\\\").replace(" ", "\\s")


def ssid_bytes(value: str) -> str:
    """SSID as the keyfile byte list ("72;105;"), which needs no escaping for any character."""
    return "".join("%d;" % b for b in value.encode("utf-8"))


@lru_cache(maxsize=1)
def _environment() -> Environment:
    """Shared, so templates are compiled once: on the Pi that takes longer than rendering them."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES), encoding="utf-8"),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,
    )
    env.filters["keyfile_string"] = keyfile_string
    env.filters["ssid_bytes"] = ssid_bytes
    return env


def render(doc: dict) -> List[Rendered]:
    """Files for the active mode of a validated document."""
    env = _environment()
    model = derive(doc)
    return [
        Rendered(f.path, f.perms, env.get_template(f.template).render(**model).encode("utf-8"))
        for f in FILES
        if model["mode"] in f.modes and (not f.when or model[f.when])
    ]
