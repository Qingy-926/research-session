# pyright: basic
"""Verify the supplied baseline example, without estimating a baseline."""

import csv
import json
from decimal import Decimal
from pathlib import Path

SPEC = Path(__file__).resolve().parents[1] / "examples/ecg-gallery/ecg-baseline.json"


def samples(path: Path) -> list[tuple[Decimal, Decimal]]:
    with path.open(encoding="utf-8", newline="") as stream:
        rows = [(Decimal(row["time_s"]), Decimal(row["amplitude_mV"])) for row in csv.DictReader(stream)]
    if not rows or not all(t.is_finite() and v.is_finite() for t, v in rows):
        raise ValueError(f"{path.name}: expected finite time_s and amplitude_mV")
    if any(t <= rows[i - 1][0] for i, (t, _) in enumerate(rows) if i):
        raise ValueError(f"{path.name}: time_s must strictly increase")
    return rows


def check(spec: Path) -> int:
    panels = json.loads(spec.read_bytes())["panels"]
    raw, baseline, corrected = (samples(spec.parent / panel["csv"]) for panel in panels)
    for line, (a, b, c) in enumerate(zip(raw, baseline, corrected, strict=True), 2):
        if not a[0] == b[0] == c[0] or a[1] - b[1] != c[1]:
            raise ValueError(f"{spec.name}:{line}: expected aligned raw - baseline = corrected (mV)")
    return len(raw)


if __name__ == "__main__":
    print(f"{SPEC.name}: {check(SPEC)} aligned samples OK")
