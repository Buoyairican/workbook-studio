"""The fill ladder — the inverse of density.py.

`density.py` answers "this page is too long". Nothing answered "this page is
too short", which is why 8.5x11 pages carrying a 6x9 payload printed with a
third of the sheet blank: the fitter measured them, found no overflow, and
declared them fitted.

Three rungs, applied in order and stopped as soon as the page reaches the
trim's `min_fill`. Every rung buys height that a child can use — writing rows,
counting objects, breathing room between blocks — never blank padding:

    1. loosen block gaps and writing rows      (+12%)
    2. step the counting icons up a size       (+26%)
    3. centre the stack                        (+42%)

Rung 3 is a confession, not a fix. A page that needs it has nothing growable
on it — usually two prose blocks — and the honest repair is a third block in
the plan. `FillReport.starved` is the list of those pages.

Like the density ladder: deterministic, bounded, never calls a model.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

LADDER = ("gaps", "icons", "centre")


@dataclass(frozen=True)
class Fill:
    rung: int = 0

    @property
    def exhausted(self) -> bool:
        return self.rung >= len(LADDER)

    def next(self) -> "Fill":
        return replace(self, rung=min(self.rung + 1, len(LADDER)))

    def label(self) -> str:
        return "none" if self.rung == 0 else "+".join(LADDER[: self.rung])


@dataclass
class FillReport:
    rounds: int = 0
    grown: dict[int, str] = field(default_factory=dict)      # page -> rung label
    starved: dict[int, float] = field(default_factory=dict)  # page -> final fill
    fill_before: dict[int, float] = field(default_factory=dict)

    def summary(self) -> str:
        bits = [f"{self.rounds} fill round(s)"]
        if self.grown:
            bits.append(f"{len(self.grown)} page(s) grown")
        if self.starved:
            worst = sorted(self.starved.items(), key=lambda kv: kv[1])[:6]
            bits.append(
                "WARNING "
                f"{len(self.starved)} page(s) still short: "
                + ", ".join(f"p{n} {f:.0%}" for n, f in worst)
                + " — these pages need another block, not more space"
            )
        return "; ".join(bits)
