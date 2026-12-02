"""Download the public AHRQ MEPS files the US clinical model is trained on, and verify them by SHA-256.

    python ml/fetch_meps.py            # download + verify + unzip into data/raw/
    python ml/fetch_meps.py --verify   # only verify files already present

Then reproduce the US_CLINICAL_MEPS suite:

    python -m pipelines.ingest_us_meps --source live      (run from ml/; about 1 minute)
    python train.py --suites US_CLINICAL_MEPS             (run from ml/; tens of minutes, see docs/BENCHMARKS.md)

The hashes below are of the files as published by AHRQ and used for the committed models. If AHRQ republishes a
file the hash check fails loudly instead of silently training on different data.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
import zipfile
from pathlib import Path

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"
FILES = {
    "us_meps_h243": {"url": "https://meps.ahrq.gov/data_files/pufs/h243/h243dta.zip", "zip": "h243dta.zip",
                     "zip_sha256": "7fc534de09eff5fd81facb74d61511d322ebe8bc45af7b75441204fcaf9fb454",
                     "dta": "h243.dta",
                     "dta_sha256": "34eabaf848b9f5c038282af500227b818187ee776c6f09ac026d2add48cf549e"},
    "us_meps_h251": {"url": "https://meps.ahrq.gov/data_files/pufs/h251/h251dta.zip", "zip": "h251dta.zip",
                     "zip_sha256": "82e321f4b372043154355de3257758a89728873b171ef2d12f5efff01fb7c0b1",
                     "dta": "h251.dta",
                     "dta_sha256": "1de0133d0d5a4eeef1f08b60931e0d2669de1507007fd8fabdb84e1c0d15ffb5"},
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verify", action="store_true", help="only verify files already present")
    a = ap.parse_args()
    ok = True
    for folder, f in FILES.items():
        d = RAW / folder
        d.mkdir(parents=True, exist_ok=True)
        zpath, dpath = d / f["zip"], d / f["dta"]
        if not a.verify and not zpath.exists():
            print(f"downloading {f['url']}")
            urllib.request.urlretrieve(f["url"], zpath)  # noqa: S310 - fixed https URL of a public government file
        if zpath.exists():
            got = sha256(zpath)
            print(f"{zpath.name}: {'OK' if got == f['zip_sha256'] else 'MISMATCH ' + got}")
            ok &= got == f["zip_sha256"]
            if not dpath.exists() and got == f["zip_sha256"]:
                with zipfile.ZipFile(zpath) as z:
                    z.extract(f["dta"], d)
        if dpath.exists():
            got = sha256(dpath)
            print(f"{dpath.name}: {'OK' if got == f['dta_sha256'] else 'MISMATCH ' + got}")
            ok &= got == f["dta_sha256"]
        else:
            print(f"{dpath} missing")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
