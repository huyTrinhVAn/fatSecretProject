"""Copy secrets from .env to SSM Parameter Store (SecureString). Never prints them.

python infra/put_secrets.py [--region us-east-1] [--prefix /nutriguard]

Also creates NUTRIGUARD_API_KEY (the x-api-key callers must send) if it doesn't exist
yet, and saves it to infra/.api_key (git-ignored) so you can call the API.
Needs boto3 and AWS credentials allowed to ssm:PutParameter.
"""

import argparse
import secrets
import sys
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parent.parent
FROM_ENV = ("FATSECRET_CLIENT_ID", "FATSECRET_CLIENT_SECRET", "ANTHROPIC_API_KEY")
KEY_FILE = ROOT / "infra" / ".api_key"


def read_env(path: Path) -> dict:
    env = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--prefix", default="/nutriguard")
    args = p.parse_args()

    env = read_env(ROOT / ".env")
    missing = [k for k in FROM_ENV if not env.get(k)]
    if missing:
        sys.exit(f".env is missing {missing}")
    ssm = boto3.client("ssm", region_name=args.region)

    def put(name: str, value: str) -> None:
        ssm.put_parameter(Name=f"{args.prefix}/{name}", Value=value, Type="SecureString",
                          Overwrite=True)
        print(f"  set {args.prefix}/{name}")

    for k in FROM_ENV:
        put(k, env[k])
    for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):  # optional
        if env.get(k):
            put(k, env[k])

    if KEY_FILE.exists():
        api_key = KEY_FILE.read_text(encoding="utf-8").strip()
    else:
        api_key = secrets.token_urlsafe(32)
        KEY_FILE.write_text(api_key + "\n", encoding="utf-8")
    put("NUTRIGUARD_API_KEY", api_key)
    print(f"API key for x-api-key saved in {KEY_FILE.relative_to(ROOT)} (git-ignored)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
