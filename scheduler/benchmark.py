"""Повторяемые замеры на синтетике. Время генерации не входит в бюджет поиска."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from typing import Any

from .gaps import gap_metrics
from .generator import GenParams, generate
from .serialization import problem_to_dict
from .solver import CpSatSolver, Progress, SolveParams
from .validator import validate


def environment() -> dict[str, Any]:
    root = Path(__file__).resolve().parent
    try:
        rev = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        rev = None
    h = hashlib.sha256()
    for file in sorted(root.rglob("*.py")):
        h.update(file.relative_to(root).as_posix().encode())
        h.update(file.read_bytes())
    return dict(
        revision=rev,
        source_sha256=h.hexdigest(),
        python=platform.python_version(),
        ortools=version("ortools"),
        os=platform.system(),
        machine=platform.machine(),
        cpus=os.cpu_count(),
        affinity=sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
        hash_seed=os.getenv("PYTHONHASHSEED"),
    )


def measure(seed: int, tight: float, params: SolveParams, repeat: int) -> dict[str, Any]:
    g = generate(GenParams(seed=seed, tightness=tight))
    planted = validate(g.problem, g.planted, params.profile)
    if not planted.ok:
        raise ValueError(planted.summary())
    fingerprint = hashlib.sha256(json.dumps(problem_to_dict(g.problem), sort_keys=True).encode()).hexdigest()
    trace: list[dict[str, Any]] = []

    def progress(event: Progress) -> None:
        trace.append(dict(**asdict(event), since_start_s=round(time.monotonic() - start, 3)))

    start = time.monotonic()
    res = CpSatSolver().solve(g.problem, params, progress)
    elapsed = time.monotonic() - start
    v = res.variants[0] if res.variants else None
    report = validate(g.problem, v.schedule, params.profile) if v else None
    if v and report and (not report.ok or report.total != v.total):
        raise AssertionError(report.summary())
    rss = None
    if sys.platform == "linux":
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return dict(
        seed=seed,
        tightness=tight,
        repeat=repeat,
        solver_seed=params.seed,
        workers=params.workers,
        time_limit_s=params.time_limit_s,
        items=len(g.problem.items),
        input_sha256=fingerprint,
        status=res.status.value,
        first_s=next((x["since_start_s"] for x in trace if x["solutions"]), None),
        total_s=round(elapsed, 3),
        penalty=v.total if v else None,
        planted_penalty=planted.total,
        waiting=gap_metrics(g.problem, v.schedule.assignments) if v else None,
        planted_waiting=gap_metrics(g.problem, g.planted.assignments),
        ratio=v.total / planted.total if v and planted.total else None,
        hard_violations=len(report.hard) if report else None,
        objective=v.objective if v else None,
        bound=v.bound if v else None,
        gap=abs(v.objective - v.bound) / max(1, abs(v.objective))
        if v and any(x["objective"] is not None for x in trace)
        else None,
        breakdown={c.value: n for c, n in report.breakdown.items() if n} if report else {},
        planted_breakdown={c.value: n for c, n in planted.breakdown.items() if n},
        diagnostics=res.diagnostics,
        progress=trace,
        process_peak_kib=rss,
        room_cuts=v.schedule.meta["room_cuts"] if v else None,
        room_s=v.schedule.meta["room_s"] if v else None,
    )
