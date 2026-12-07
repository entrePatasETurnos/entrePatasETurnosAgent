"""Builds a test image from a *copy* of the repository with decoy secrets planted in it.

The real working tree (and any real .env in it) is never modified or copied: every
``.env*`` file is skipped during the copy, then decoys are written into the copy only.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TEST_IMAGE = "entrepataseturnos/entrepataseturnos-agent:pytest-decoy"
DECOY_TOKEN = f"sk-decoy-{uuid.uuid4().hex}"
DECOY_FILES = (".env", ".env.local", ".env.production", "secrets.json")


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def _repo_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=REPO,
        capture_output=True,
        check=True,
    ).stdout.decode()
    return [f for f in out.split("\0") if f and not Path(f).name.startswith(".env")]


@pytest.fixture(scope="session")
def decoy_image(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    if not _docker_available():
        pytest.skip("Docker is not available")
    ctx = tmp_path_factory.mktemp("build-context")
    for rel in _repo_files():
        src = REPO / rel
        if src.is_file():
            dest = ctx / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    # Plant decoys: secrets at the root, inside src/, and a fake .git directory.
    for name in DECOY_FILES:
        (ctx / name).write_text(f"OPENAI_API_KEY={DECOY_TOKEN}\n")
    (ctx / "src" / ".env").write_text(f"OPENAI_API_KEY={DECOY_TOKEN}\n")
    (ctx / ".git").mkdir(exist_ok=True)
    (ctx / ".git" / "config").write_text(f"[credential]\n token = {DECOY_TOKEN}\n")

    subprocess.run(
        ["docker", "buildx", "build", "--load", "-t", TEST_IMAGE, str(ctx)],
        check=True,
        capture_output=True,
    )
    yield TEST_IMAGE
    subprocess.run(["docker", "image", "rm", "-f", TEST_IMAGE], capture_output=True)
