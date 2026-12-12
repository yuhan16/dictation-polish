"""``bench``: latency and output comparison of backends on real dictation samples."""

from __future__ import annotations

import statistics
import threading
import time
from pathlib import Path

from . import backends, config as cfgmod
from .prompt import sanitize


def _p90(values: list[float]) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=10, method="inclusive")[-1]


def run(samples_dir: Path, backend_names: list[str], runs: int, out_dir: Path,
        cfg: cfgmod.Config, echo=print) -> int:
    samples = sorted(p for p in samples_dir.iterdir() if p.suffix in (".txt", ".md") and p.is_file())
    if not samples:
        echo(f"no .txt/.md samples in {samples_dir}")
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: list[tuple[str, float, float, int, int]] = []

    for name in backend_names:
        backend = backends.create(name, cfg)
        times: list[float] = []
        errors = suspicious = 0
        echo(f"== {name} ({cfg.backend_model(name) or 'default model'})")
        for sample in samples:
            draft = sample.read_text(encoding="utf-8").strip()
            first_output: str | None = None
            for i in range(runs):
                t = time.monotonic()
                try:
                    raw = backend.polish(draft, threading.Event())
                    elapsed = time.monotonic() - t
                    checked = sanitize.check(raw, draft)
                except Exception as e:  # keep going; report at the end
                    errors += 1
                    echo(f"  {sample.name} run {i + 1}: ERROR {e}")
                    continue
                times.append(elapsed)
                flag = ""
                if checked.suspicious:
                    suspicious += 1
                    flag = f"  [suspicious: {checked.suspicious}]"
                echo(f"  {sample.name} run {i + 1}: {elapsed:.2f}s{flag}")
                if first_output is None:
                    first_output = checked.text
            if first_output is not None:
                dest = out_dir / sample.stem
                dest.mkdir(exist_ok=True)
                (dest / "draft.txt").write_text(draft + "\n", encoding="utf-8")
                (dest / f"{name}.txt").write_text(first_output + "\n", encoding="utf-8")
        if times:
            summary.append((name, statistics.median(times), _p90(times), errors, suspicious))
        else:
            summary.append((name, float("nan"), float("nan"), errors, suspicious))

    echo("")
    echo(f"{'backend':<12} {'median':>8} {'p90':>8} {'errors':>7} {'suspicious':>11}")
    for name, med, p90, err, sus in summary:
        if med != med:  # NaN: every run failed
            echo(f"{name:<12} {'-':>8} {'-':>8} {err:>7} {sus:>11}")
        else:
            echo(f"{name:<12} {med:>7.2f}s {p90:>7.2f}s {err:>7} {sus:>11}")
    echo(f"\noutputs side by side in {out_dir}")
    return 0
