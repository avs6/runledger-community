"""Gateway writer processes (W5-D): how many run, and the supervisor that keeps them up.

The writer is CPU-bound, so one container runs several writer processes, each its own
consumer of the stream's group.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from runledger_api.core.config import settings
from runledger_api.workers import gateway_writer


def test_explicit_setting_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "gateway_writer_processes", 3)
    monkeypatch.setattr(gateway_writer, "available_cpus", lambda: 16)
    assert gateway_writer.writer_processes() == 3


def test_auto_follows_cpus_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "gateway_writer_processes", 0)
    monkeypatch.setattr(gateway_writer, "available_cpus", lambda: 2)
    assert gateway_writer.writer_processes() == 2
    monkeypatch.setattr(gateway_writer, "available_cpus", lambda: 64)
    assert gateway_writer.writer_processes() == 8


def test_cgroup_quota_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A Kubernetes limit of 500m is one writer, not one per node CPU."""
    real_path = gateway_writer.Path

    def fake_path(value: str) -> Path:
        if value == "/sys/fs/cgroup/cpu.max":
            return tmp_path / "cpu.max"
        return real_path(value)

    monkeypatch.setattr(gateway_writer, "Path", fake_path)
    (tmp_path / "cpu.max").write_text("50000 100000\n")
    assert gateway_writer.available_cpus() == 1
    (tmp_path / "cpu.max").write_text("250000 100000\n")
    assert gateway_writer.available_cpus() == 3
    (tmp_path / "cpu.max").write_text("max 100000\n")
    assert gateway_writer.available_cpus() == (
        len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    )


def _exit_soon() -> None:  # a writer process that dies (module level: spawn pickles it)
    time.sleep(0.2)


def _run_forever() -> None:
    while True:
        time.sleep(0.1)


def test_supervisor_restarts_and_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[int] = []
    real_get_context = gateway_writer.multiprocessing.get_context

    class _Ctx:
        def __init__(self) -> None:
            self._ctx = real_get_context("spawn")

        def Process(self, **kw: object):  # noqa: N802, ANN202
            proc = self._ctx.Process(**kw)
            started.append(1)
            return proc

    monkeypatch.setattr(gateway_writer.multiprocessing, "get_context", lambda _m: _Ctx())
    monkeypatch.setattr(gateway_writer.time, "sleep", lambda _s: None)  # no crash-loop wait
    stop = threading.Event()
    runner = threading.Thread(
        target=gateway_writer.supervise,
        args=(2,),
        kwargs={"target": _exit_soon, "poll_s": 0.2, "stop_event": stop},
    )
    runner.start()
    deadline = time.monotonic() + 30
    while len(started) < 4 and time.monotonic() < deadline:  # 2 first, then restarts
        stop.wait(0.05)
    stop.set()
    runner.join(40)
    assert not runner.is_alive()
    assert len(started) >= 4, started


def test_supervisor_stops_live_children() -> None:
    stop = threading.Event()
    runner = threading.Thread(
        target=gateway_writer.supervise,
        args=(2,),
        kwargs={"target": _run_forever, "poll_s": 0.1, "stop_event": stop},
    )
    runner.start()
    stop.wait(3)  # let them start
    stop.set()
    runner.join(40)
    assert not runner.is_alive()  # terminated (or killed) and joined
