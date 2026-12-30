"""Brings a new machine to the same state as the one that ran the earlier benchmarks, and measures how fast it is.

An empty package cache or a missing database image would otherwise count as agent time. Run it before the first
run on a machine. Compare the speed with the other machines, because agent time depends on it."""

import hashlib
import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

IMAGES = ["postgres:17", "postgres:18.6", "testcontainers/ryuk:0.14.0"]
TEMPLATES = "Aspire.ProjectTemplates@17.0.2"
PACKAGES = Path(__file__).with_name("packages.txt")  # one line for each package: id and version


def restore() -> None:
    versions = defaultdict(list)
    for line in PACKAGES.read_text().splitlines():
        name, version = line.split()
        versions[name].append(f"[{version}]")
    items = "\n".join(f'    <PackageDownload Include="{n}" Version="{";".join(v)}" />' for n, v in versions.items())
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "all.csproj").write_text(f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>
  <ItemGroup>
{items}
  </ItemGroup>
</Project>""")
        run("dotnet", "restore", tmp, "-v", "q", "--nologo")


def run(*command: str, fine: tuple[int, ...] = (0,)) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    print("ok  " if result.returncode in fine else "FAIL", " ".join(command)[:100], flush=True)
    if result.returncode not in fine:
        print((result.stdout + result.stderr)[-1500:])
        run.failed = True


run.failed = False


def templates() -> None:
    """The exit code does not tell whether they are there: 106 means installed already, and also that the search of NuGet is blocked."""
    name, version = TEMPLATES.split("@")

    def there() -> bool:
        listed = subprocess.run(["dotnet", "new", "uninstall"], capture_output=True, text=True, check=False).stdout
        return re.search(rf"{re.escape(name)}\s+Version: {re.escape(version)}\s", listed) is not None

    if not there():
        subprocess.run(["dotnet", "new", "install", TEMPLATES], capture_output=True, check=False)
    if there():
        print("ok   templates", TEMPLATES, flush=True)
        return
    with tempfile.TemporaryDirectory() as tmp:  # the package itself comes from another host than the search
        file = Path(tmp) / f"{name}.{version}.nupkg".lower()
        run("curl", "-sSfL", "-o", str(file), f"https://api.nuget.org/v3-flatcontainer/{name.lower()}/{version}/{file.name}")
        run("dotnet", "new", "install", str(file))
    if not there():
        print("FAIL templates", TEMPLATES, "are not installed", flush=True)
        run.failed = True


def work(_: int = 0) -> float:
    start, data = time.perf_counter(), b"x" * 65536
    for _i in range(12000):
        data = hashlib.sha256(data).digest() * 2048
    return time.perf_counter() - start


def speed() -> None:
    cores = os.cpu_count() or 1
    single = min(work() for _ in range(3))
    with multiprocessing.Pool(cores) as pool:
        together = max(pool.map(work, range(cores)))
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    print(f"speed: {cores} cores, {memory:.0f} GB, one core {single:.2f} s, all cores {together:.2f} s")


if __name__ == "__main__":
    if "--speed" not in sys.argv:
        for image in IMAGES:
            run("docker", "pull", "-q", image)
        templates()
        restore()
    speed()
    sys.exit(run.failed)
