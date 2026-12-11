#!/usr/bin/env python3
"""Fail if a runtime dependency uses a license outside the allowlist.

    python scripts/check-licenses.py npm      (reads frontend/package-lock.json)
    uv run python ../scripts/check-licenses.py python   (inside backend/, uses pip-licenses)
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ALLOW = {"MIT", "MIT-0", "ISC", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "Apache 2.0", "Apache Software License",
         "BSD License", "MIT License", "ISC License (ISCL)", "ISC License", "Python Software Foundation License", "PSF-2.0",
         "Mozilla Public License 2.0 (MPL 2.0)", "MPL-2.0", "OFL-1.1", "0BSD", "BlueOak-1.0.0", "CC0-1.0",
         "The Unlicense (Unlicense)", "Unlicense", "Apache-2.0 OR BSD-3-Clause", "MIT OR Apache-2.0",
         "Apache-2.0 OR MIT", "(MIT OR CC0-1.0)", "BSD-3-Clause OR MIT", "CC-BY-4.0"}
IGNORE = {"llm-ark", "llm-ark-frontend", "model-mirror-cli"}  # this project (MIT) and the vendored fork (MIT)


def check_npm() -> int:
    lock = json.loads((Path(__file__).resolve().parent.parent / "frontend" / "package-lock.json").read_text())
    bad = []
    for path, meta in lock.get("packages", {}).items():
        if not path or meta.get("dev"):
            continue
        name = path.split("node_modules/")[-1]
        lic = meta.get("license")
        if name in IGNORE:
            continue
        if lic not in ALLOW:
            bad.append(f"{name}: {lic}")
    for line in bad:
        print("disallowed license:", line)
    print(f"npm runtime packages checked; {len(bad)} problem(s)")
    return 1 if bad else 0


def check_python() -> int:
    out = subprocess.run(["pip-licenses", "--format=json", "--with-system", "--from=mixed"], capture_output=True,
                         text=True, check=True).stdout
    dev_only = {"pytest", "pytest-timeout", "ruff", "pip-audit", "pip-licenses", "iniconfig", "pluggy", "pygments",
                "prettytable", "wcwidth", "cyclonedx-python-lib", "pip-requirements-parser", "pip-api", "boolean.py",
                "license-expression", "packageurl-python", "py-serializable", "sortedcontainers", "defusedxml",
                "cachecontrol", "msgpack", "toml", "tomli", "tomli-w", "platformdirs", "rich", "markdown-it-py",
                "mdurl", "pip", "setuptools", "requests", "urllib3", "charset-normalizer", "lxml", "pyparsing",
                "packaging", "filelock"}
    bad = []
    for pkg in json.loads(out):
        name, lic = pkg["Name"], pkg["License"]
        if name in IGNORE or name.lower().replace("_", "-") in dev_only:
            continue
        parts = set()
        for token in re.split(r"\s+(?:AND|OR)\s+|;", lic):
            token = token.strip()
            if token.startswith("(") and token.endswith(")"):
                token = token[1:-1].strip()
            if token:
                parts.add(token)
        if lic not in ALLOW and not (parts and parts <= ALLOW):
            bad.append(f"{name}: {lic}")
    for line in bad:
        print("review license:", line)
    print(f"python packages checked; {len(bad)} to review")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit({"npm": check_npm, "python": check_python}[sys.argv[1]]())
