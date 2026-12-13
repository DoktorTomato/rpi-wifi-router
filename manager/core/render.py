from __future__ import annotations

from dataclasses import dataclass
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


def render(doc: dict) -> List[Rendered]:
    """Files for the active mode of a validated document."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES), encoding="utf-8"),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,
    )
    model = derive(doc)
    return [
        Rendered(f.path, f.perms, env.get_template(f.template).render(**model).encode("utf-8"))
        for f in FILES
        if model["mode"] in f.modes
    ]
