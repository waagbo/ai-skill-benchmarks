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


class NotStarted(Exception):
    pass


def accept(benchmark: Benchmark, workspace: Path, out: Path, earlier: Path | None = None) -> dict[str, Any]:
    """Runs the suite. For a follow-up, 'earlier' is the application it started from: its data has to survive, and its features too."""
    config = benchmark.manifest["acceptance"]
    out.mkdir(parents=True, exist_ok=True)
    first = benchmark.continues
    suites = [b.dir / b.manifest["acceptance"]["suite"] for b in (first, benchmark) if b]
    with tempfile.TemporaryDirectory(prefix="bench-acceptance-") as tmp:
        copy = Path(tmp) / "app"
        if "start" not in config:
            _copy(workspace, copy)
            return _combined([_run_suite(s, [str(copy)], out) for s in suites])
        if _answers(config["url"]):
            raise BenchError(f"{config['url']} is already in use. Stop that program first.")
        reports = []
        if earlier and "upgrade" in config:
            with aspire_cleanup():
                reports.append(_upgrade(benchmark.dir / config["upgrade"], config, earlier, workspace, copy, out))
        with aspire_cleanup():
            _copy(workspace, copy)
            try:
                with _application(config, copy, out):
                    reports += [_run_suite(s, [config["url"]], out) for s in suites]
            except NotStarted as e:
                return _not_started(out, str(e))
        result = _combined(reports)
        (out / "acceptance.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return result


def _upgrade(script: Path, config: dict[str, Any], earlier: Path, workspace: Path, copy: Path, out: Path) -> dict[str, Any]:
    """The old version creates data, then the new version starts in the same folder, which gives it the same database."""
    failed = lambda reason: {"checks": [{"id": "upgrade-data", "title": "Data from the old version is still there", "passed": False, "reason": reason}], "page_errors": []}
    for phase, source in (("before", earlier), ("after", workspace)):
        _copy(source, copy)
        try:
            with _application(config, copy, out):
                report = _run_suite(script, [phase, config["url"]], out)
        except NotStarted as e:
            return failed(f"not tested, because the old version does not start. {e}" if phase == "before" else f"The new version does not start on the old database. {e}")
        if phase == "before" and report["passed"] < report["total"]:
            return failed(f"not tested, because the old version could not store the data: {report['checks'][0]['reason']}")
    return report


def _copy(source: Path, target: Path) -> None:
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(*IGNORED), symlinks=True)


def _combined(reports: list[dict[str, Any]]) -> dict[str, Any]:
    checks = [c for r in reports for c in r["checks"]]
    return {"started": True, "passed": sum(c["passed"] for c in checks), "total": len(checks), "checks": checks, "page_errors": [e for r in reports for e in r.get("page_errors", [])]}


@contextlib.contextmanager
def _application(config: dict[str, Any], folder: Path, out: Path) -> Iterator[None]:
    if "build" in config:
        build = subprocess.run(config["build"], cwd=folder, env=ENV, capture_output=True, text=True, timeout=900)
        if build.returncode:
            raise NotStarted("The build failed: " + (build.stdout + build.stderr)[-1500:])
    with (out / "app.log").open("w", encoding="utf-8") as log, _process(config["start"], folder, log) as process:
        deadline = time.monotonic() + config["start_timeout_seconds"]
        while not _answers(config["url"]):
            if process.poll() is not None or time.monotonic() > deadline:
                reason = "The start command ended" if process.poll() is not None else "Timed out waiting for the application"
                raise NotStarted(f"{reason}. {(out / 'app.log').read_text(encoding='utf-8', errors='replace')[-1500:]}")
            time.sleep(1)
        yield


def _run_suite(suite: Path, arguments: list[str], out: Path) -> dict[str, Any]:
    try:
        result = subprocess.run(["node", str(suite), *arguments, str(out)], capture_output=True, text=True, timeout=SUITE_TIMEOUT)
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
