"""Shared ML test configuration."""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

import medcostiq_ml  # noqa: F401  -- sets the OpenBLAS thread limit before any test imports numpy

REPO_ROOT = Path(__file__).resolve().parents[2]


def _tracked_data_files() -> dict[str, str]:
    """SHA-256 of every git-tracked file under data/ and ml/artifacts/ (empty when git is unavailable)."""
    try:
        names = subprocess.run(["git", "ls-files", "-z", "--", "data", "ml/artifacts"], cwd=REPO_ROOT, check=True,
                               capture_output=True).stdout.decode("utf-8").split("\0")
    except (OSError, subprocess.CalledProcessError):
        return {}
    out: dict[str, str] = {}
    for name in filter(None, names):
        path = REPO_ROOT / name
        if path.is_file():
            out[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


@pytest.fixture(scope="session", autouse=True)
def tracked_data_is_left_alone() -> Iterator[None]:
    """The test run must not rewrite committed fixtures or model artefacts (a pipeline test once overwrote
    data/fixtures/us_legacy_clean.provenance.json because it ignored ``output_dir``)."""
    before = _tracked_data_files()
    yield
    after = _tracked_data_files()
    changed = sorted(name for name, digest in before.items() if after.get(name) != digest)
    assert not changed, f"tests modified committed files: {changed}"
