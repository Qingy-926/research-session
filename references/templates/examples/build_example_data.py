"""Generate deterministic CSV fixtures for the figure-skill examples."""

import csv
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FS = 100.0
DURATION_S = 4.0
BEATS_S = (0.8, 1.8, 2.8, 3.8)


def gaussian(value, center, width):
    return math.exp(-((value - center) ** 2) / (2.0 * width ** 2))


def ecg_amplitude(t):
    value = 0.005 * math.sin(2.0 * math.pi * 0.3 * t)
    for beat in BEATS_S:
        offset = t - beat
        value += 0.12 * gaussian(offset, -0.18, 0.035)
        value -= 0.15 * gaussian(offset, -0.025, 0.012)
        value += 1.00 * gaussian(offset, 0.000, 0.012)
        value -= 0.25 * gaussian(offset, 0.035, 0.014)
        value += 0.30 * gaussian(offset, 0.220, 0.060)
    return value


def write_ecg():
    rows = []
    samples = int(round(FS * DURATION_S))
    peak_indices = {int(round(beat * FS)) for beat in BEATS_S}
    for index in range(samples + 1):
        t = index / FS
        rows.append((t, ecg_amplitude(t), int(index in peak_indices)))
    path = ROOT.parents[2] / "domains/ecg/examples/ecg-signal.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("time_s", "amplitude_mV", "r_peak"))
        writer.writerows((f"{t:.6f}", f"{value:.6f}", flag) for t, value, flag in rows)
    return path


def write_roc(name, exponent):
    path = ROOT / f"roc-{name}.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("fpr", "tpr"))
        for step in range(21):
            fpr = step / 20.0
            tpr = 0.0 if step == 0 else 1.0 if step == 20 else fpr ** exponent
            writer.writerow((f"{fpr:.3f}", f"{tpr:.6f}"))
    return path


def main():
    print(write_ecg())
    print(write_roc("model-a", 0.30))
    print(write_roc("model-b", 0.55))


if __name__ == "__main__":
    main()
