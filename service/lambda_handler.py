"""AWS Lambda entry point (Function URL -> Mangum -> FastAPI).

Secrets live in SSM Parameter Store (SecureString) under SSM_PREFIX, not in Lambda env
vars or Terraform state. They are read once per cold start into os.environ, before the
app's settings are first built.
"""

import os

import boto3  # provided by the Lambda Python runtime

SECRET_NAMES = ("FATSECRET_CLIENT_ID", "FATSECRET_CLIENT_SECRET", "ANTHROPIC_API_KEY",
                "NUTRIGUARD_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")


def _load_secrets() -> None:
    prefix = os.environ.get("SSM_PREFIX")
    if not prefix:
        return
    ssm = boto3.client("ssm")
    resp = ssm.get_parameters(Names=[f"{prefix}/{n}" for n in SECRET_NAMES],
                              WithDecryption=True)
    for p in resp["Parameters"]:
        os.environ[p["Name"].rsplit("/", 1)[-1]] = p["Value"]
    missing = resp.get("InvalidParameters") or []
    if missing:
        print(f"WARNING missing SSM parameters: {missing}")


_load_secrets()

from mangum import Mangum  # noqa: E402

from service.app import app  # noqa: E402

handler = Mangum(app, lifespan="off")
