"""Verify every committed model artefact against the SHA-256 recorded in registry.json (nothing is unpickled).

    python ml/verify_artifacts.py [artifacts_dir]

Model files are joblib pickles, and loading a pickle runs code, so the runtime refuses any file whose hash does not
match. This script runs the same check over the whole set (CI runs it on every push).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from medcostiq_ml.serving import ModelRegistry  # noqa: E402


def main() -> int:
    reg = ModelRegistry(sys.argv[1] if len(sys.argv) > 1 else None)
    problems = reg.verify_all()
    n = len(reg.registry["versions"]) + len({r["mode"] for r in reg.registry["versions"]})
    if problems:
        print("\n".join(problems))
        return 1
    print(f"{n} artefacts verified against registry.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
