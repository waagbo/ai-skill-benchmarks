"""Starts a submission, runs the acceptance suite of the benchmark against it, and cleans up."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterator

from .analyze import ENV, IGNORED
from .config import BenchError, Benchmark

ASPIRE_LABEL = "com.microsoft.developer.usvc-dev.creatorProcessId"
SUITE_TIMEOUT = 600


def accept(benchmark: Benchmark, workspace: Path, out: Path) -> dict[str, Any]:
    config = benchmark.manifest["acceptance"]
    out.mkdir(parents=True, exist_ok=True)
    suite = benchmark.dir / config["suite"]
    with tempfile.TemporaryDirectory(prefix="bench-acceptance-") as tmp, aspire_cleanup():
        copy = Path(tmp) / "app"
        shutil.copytree(workspace, copy, ignore=shutil.ignore_patterns(*IGNORED), symlinks=True)
        if "start" not in config:
            return _run_suite(suite, str(copy), out)
        if _answers(config["url"]):
            raise BenchError(f"{config['url']} is already in use. Stop that program first.")
        if "build" in config:
            build = subprocess.run(config["build"], cwd=copy, env=ENV, capture_output=True, text=True, timeout=900)
            if build.returncode:
                return _not_started(out, "The build failed: " + (build.stdout + build.stderr)[-1500:])
        with (out / "app.log").open("w", encoding="utf-8") as log, _process(config["start"], copy, log) as process:
            deadline = time.monotonic() + config["start_timeout_seconds"]
            while not _answers(config["url"]):
                if process.poll() is not None or time.monotonic() > deadline:
                    reason = "The start command ended" if process.poll() is not None else "Timed out waiting for the application"
                    return _not_started(out, f"{reason}. {(out / 'app.log').read_text(encoding='utf-8', errors='replace')[-1500:]}")
                time.sleep(1)
            return _run_suite(suite, config["url"], out)


def _run_suite(suite: Path, target: str, out: Path) -> dict[str, Any]:
    try:
        result = subprocess.run(["node", str(suite), target, str(out)], capture_output=True, text=True, timeout=SUITE_TIMEOUT)
    except subprocess.TimeoutExpired as e:
        raise BenchError(f"The acceptance suite did not finish within {SUITE_TIMEOUT} seconds") from e
    if result.returncode:
        raise BenchError(f"The acceptance suite itself failed:\n{(result.stdout + result.stderr)[-1500:]}")
    return json.loads((out / "acceptance.json").read_text(encoding="utf-8"))


def _not_started(out: Path, reason: str) -> dict[str, Any]:
    report = {"started": False, "reason": reason, "passed": 0, "total": 0, "checks": []}
    (out / "acceptance.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _answers(url: str) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=3):
            return True
    except urllib.error.HTTPError as e:
        return e.code < 500
    except OSError:
        return False


@contextlib.contextmanager
def _process(command: list[str], cwd: Path, log: Any) -> Iterator[subprocess.Popen[bytes]]:
    env = {**ENV, "ASPNETCORE_ENVIRONMENT": "Development", "DOTNET_ENVIRONMENT": "Development", "ASPIRE_ALLOW_UNSECURED_TRANSPORT": "true",
           "ASPNETCORE_URLS": "http://localhost:18888", "ASPIRE_DASHBOARD_OTLP_ENDPOINT_URL": "http://localhost:18889"}
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        yield process
    finally:
        for sig, patience in ((signal.SIGINT, 20), (signal.SIGTERM, 5), (signal.SIGKILL, 5)):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, sig)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(patience)
                break


def _docker(*args: str) -> list[str]:
    result = subprocess.run(["docker", *args], capture_output=True, text=True)
    return result.stdout.split() if result.returncode == 0 else []


@contextlib.contextmanager
def aspire_cleanup() -> Iterator[None]:
    """Removes the containers that Aspire created inside this block, and the volumes that are new and belong
    to them. Without this, the database of one submission could show up in the next. Never touches
    anything that existed before or that Aspire did not create."""
    if not shutil.which("docker"):
        yield
        return
    containers = lambda: set(_docker("ps", "-aq", "--no-trunc", "--filter", f"label={ASPIRE_LABEL}"))
    volumes = lambda: set(_docker("volume", "ls", "-q"))
    old_containers, old_volumes = containers(), volumes()
    seen_volumes: set[str] = set()
    try:
        yield
    finally:
        new = containers() - old_containers
        for c in new:
            seen_volumes |= set(_docker("inspect", c, "--format", '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}} {{end}}{{end}}'))
        if new:
            _docker("rm", "-f", *new)
        # Aspire removes its own containers on a clean stop, so also match its generated volume names.
        fresh = volumes() - old_volumes
        for v in fresh:
            if v in seen_volumes or ".apphost-" in v.lower():
                _docker("volume", "rm", v)
