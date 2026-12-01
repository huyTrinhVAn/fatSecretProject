"""Build build/lambda.zip for the arm64 Python 3.12 Lambda runtime (no Docker needed).

python infra/build_lambda.py

Installs Linux arm64 wheels of the runtime deps into build/lambda/, copies nutriguard/
and service/, and zips the lot. boto3 is not bundled: the Lambda runtime provides it.
"""

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "lambda"
ZIP = ROOT / "build" / "lambda.zip"
DEPS = ["anthropic>=2.14", "httpx>=0.27", "pydantic>=2.7", "pydantic-settings>=2.3",
        "fastapi>=0.110", "mangum>=0.17"]
PACKAGES = ["nutriguard", "service"]


def main() -> int:
    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir(parents=True)
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "--target", str(BUILD),
         "--platform", "manylinux2014_aarch64", "--implementation", "cp",
         "--python-version", "3.12", "--only-binary=:all:", *DEPS],
        check=True,
    )
    for pkg in PACKAGES:
        shutil.copytree(ROOT / pkg, BUILD / pkg,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    ZIP.unlink(missing_ok=True)
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(BUILD.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                z.write(f, f.relative_to(BUILD).as_posix())
    print(f"wrote {ZIP} ({ZIP.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
