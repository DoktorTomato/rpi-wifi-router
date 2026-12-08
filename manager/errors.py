from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class Problem:
    path: str
    message: str

    def __str__(self) -> str:
        return "%s: %s" % (self.path or "(root)", self.message)


class ConfigError(Exception):
    def __init__(self, problems: List[Problem]):
        super().__init__("\n".join(str(p) for p in problems))
        self.problems = problems
