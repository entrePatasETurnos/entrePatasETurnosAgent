"""Story 3: the image holds no secrets or excluded files (FR-004, FR-005, SC-002)."""

from __future__ import annotations

import json
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

import pytest

from .conftest import DECOY_TOKEN

pytestmark = pytest.mark.container

FORBIDDEN_ROOTS = ("app/tests", "app/specs", "app/.git", "app/src", "src")


def _blobs(image: str, tmp_path: Path) -> list[Path]:
    archive = tmp_path / "image.tar"
    subprocess.run(["docker", "save", "-o", str(archive), image], check=True)
    out = tmp_path / "image"
    with tarfile.open(archive) as tar:
        tar.extractall(out, filter="data")
    return [p for p in out.rglob("*") if p.is_file()]


def test_no_secrets_or_excluded_paths_in_any_layer(decoy_image: str, tmp_path: Path) -> None:
    token = DECOY_TOKEN.encode()
    layers_checked = 0
    for blob in _blobs(decoy_image, tmp_path):
        if not tarfile.is_tarfile(blob):
            assert token not in blob.read_bytes(), f"decoy secret in image metadata {blob.name}"
            continue
        layers_checked += 1
        with tarfile.open(blob) as layer:
            for member in layer:
                path = PurePosixPath(member.name.lstrip("./"))
                assert not path.name.startswith(".env"), f"env file in image: {path}"
                assert path.name != "secrets.json", f"decoy file in image: {path}"
                assert not str(path).startswith(FORBIDDEN_ROOTS), f"excluded path: {path}"
                if member.isfile():
                    fh = layer.extractfile(member)
                    assert fh is not None
                    assert token not in fh.read(), f"decoy secret inside {path}"
    assert layers_checked > 0


def test_history_and_config_hold_no_secrets(decoy_image: str) -> None:
    history = subprocess.run(
        ["docker", "history", "--no-trunc", decoy_image],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    (inspect,) = json.loads(
        subprocess.run(
            ["docker", "inspect", decoy_image], capture_output=True, text=True, check=True
        ).stdout
    )
    config = inspect["Config"]
    rendered = history + json.dumps(config)
    assert DECOY_TOKEN not in rendered
    assert not any(e.split("=", 1)[0].endswith("API_KEY") for e in config.get("Env") or [])
    assert "API_KEY" not in history


def test_runs_as_non_root_user(decoy_image: str) -> None:
    (inspect,) = json.loads(
        subprocess.run(
            ["docker", "inspect", decoy_image], capture_output=True, text=True, check=True
        ).stdout
    )
    assert inspect["Config"]["User"] == "10001:10001"
