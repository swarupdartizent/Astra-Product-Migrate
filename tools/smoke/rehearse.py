"""Rehearse a customer-cloud deployment on this machine, with the real images and the real bootstrap order.

    py -3.13 tools/smoke/rehearse.py [--keep]

Builds nothing: run it after building the images (docs/deployment.md, "Build the images"):
    docker build -f infra/docker/api.Dockerfile -t astra-migrate-api:dev .
    docker build -f infra/docker/web.Dockerfile -t astra-migrate-web:dev .

On a private Docker network it starts what the clouds provide (a PostgreSQL 17 server whose administrator has
CREATEROLE and CREATEDB but is not a superuser, as on Azure and RDS; an OIDC issuer with its own key) and then
follows the deployment guide: OpenBao on PostgreSQL storage -> bootstrap database -> bootstrap openbao -> migrate
-> API, worker, web (read-only root file systems, all capabilities dropped) -> smoke test -> remote security tests,
with real tokens signed by the rehearsal issuer. Everything is removed at the end unless --keep is given.

Differences from the clouds, by necessity: no TLS (the smoke test runs with --allow-http, the tests with
ASTRA_REMOTE_ALLOW_HTTP=1), PostgreSQL TLS disabled, OpenBao unsealed with Shamir keys kept in a temporary
directory instead of a cloud key, and the OpenBao secrets written to that directory instead of Key Vault / Secrets
Manager. Needs Docker and the platform's virtual environment (platform/.venv) for the test tools.
"""

# ruff: noqa: S603, S607 - runs the docker CLI and this repository's own tools with fixed arguments
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
NET = "astra-rehearsal"
PREFIX = "astra-rh-"
API_IMAGE = os.environ.get("ASTRA_API_IMAGE", "astra-migrate-api:dev")
WEB_IMAGE = os.environ.get("ASTRA_WEB_IMAGE", "astra-migrate-web:dev")
PG_IMAGE = "pgvector/pgvector:0.8.0-pg17"
BAO_IMAGE = "openbao/openbao:2.1.0@sha256:7de07aa6df3937d44c96c2d65c188b2d4a70546f2a764ad4510301305af6a223"
WEB_PORT, ISSUER_PORT = 18088, 18099
HOST = "host.docker.internal"  # reachable from the containers and (Docker Desktop) from this machine
ISSUER = f"http://{HOST}:{ISSUER_PORT}"
VENV_PY = ROOT / "platform" / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def log(msg: str) -> None:
    print(f"[rehearse] {msg}", flush=True)


def docker(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], check=check, text=True, capture_output=capture)


def run_job(name: str, env: dict[str, str], *args: str, mounts: list[str] | None = None) -> None:
    """One-off container (bootstrap, migrate): must exit 0."""
    cmd = ["run", "--rm", "--name", PREFIX + name, "--network", NET, "--read-only", "--cap-drop", "ALL"]
    for k, v in env.items():
        cmd += ["-e", f"{k}={v}"]
    for m in mounts or []:
        cmd += ["-v", m]
    log(f"job {name}: {' '.join(args)}")
    r = docker(*cmd, API_IMAGE, *args, check=False)
    if r.returncode != 0:
        raise SystemExit(f"job {name} failed with exit code {r.returncode}")


def wait_http(url: str, desc: str, timeout: float = 180) -> None:
    deadline = time.time() + timeout
    while True:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 - local rehearsal URLs only
                if r.status == 200:
                    log(f"{desc}: ready")
                    return
        except Exception as e:
            last = type(e).__name__
        else:
            last = "not 200"
        if time.time() > deadline:
            raise SystemExit(f"{desc} not ready after {timeout:.0f}s ({url}: {last})")
        time.sleep(3)


def cleanup() -> None:
    names = docker("ps", "-aq", "--filter", f"name={PREFIX}", capture=True, check=False).stdout.split()
    if names:
        docker("rm", "-f", "-v", *names, check=False, capture=True)
    docker("network", "rm", NET, check=False, capture=True)


def make_issuer(workdir: Path) -> tuple[Any, str]:
    """An OIDC issuer: discovery document and JWKS as static files, signing key kept here."""
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = "rehearsal-" + uuid.uuid4().hex[:8]
    pub = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    pub.update({"kid": kid, "use": "sig", "alg": "RS256"})
    srv = workdir / "issuer"
    (srv / ".well-known").mkdir(parents=True)
    (srv / ".well-known" / "openid-configuration").write_text(
        json.dumps({"issuer": ISSUER, "jwks_uri": f"{ISSUER}/jwks.json"}), encoding="utf-8")
    (srv / "jwks.json").write_text(json.dumps({"keys": [pub]}), encoding="utf-8")
    return key, kid


def token(key: Any, kid: str, email: str) -> str:
    import jwt

    now = int(time.time())
    return jwt.encode({"iss": ISSUER, "sub": "sub-" + email, "aud": "astra-api", "iat": now, "exp": now + 1800,
                       "auth_time": now, "email": email, "email_verified": True, "name": email.split("@")[0],
                       "amr": ["pwd", "otp"]}, key, algorithm="RS256", headers={"kid": kid})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--keep", action="store_true", help="leave the rehearsal running")
    args = ap.parse_args()
    if not VENV_PY.exists():
        raise SystemExit("platform/.venv is missing: cd platform && py -3.13 -m uv sync")
    if str(VENV_PY.parent.parent) not in sys.prefix:
        # Re-run inside the platform environment (PyJWT, cryptography, httpx, pytest).
        return subprocess.call([str(VENV_PY), __file__, *sys.argv[1:]])

    cleanup()
    work = Path(tempfile.mkdtemp(prefix="astra-rehearsal-"))
    pw = {k: secrets.token_urlsafe(24) for k in ("root", "admin", "owner", "app", "prov", "bao")}
    admin_email = "rehearsal.admin@example.com"
    ok = False
    try:
        key, kid = make_issuer(work)
        bao_secrets = work / "bao-secrets"
        bao_secrets.mkdir()
        os.chmod(bao_secrets, 0o777)  # noqa: S103 - temporary dir written by the image's uid 10001 via bind mount

        docker("network", "create", NET, capture=True)
        log("PostgreSQL 17 (pgvector) with a non-superuser administrator, as on managed services")
        docker("run", "-d", "--name", PREFIX + "pg", "--network", NET, "-e", f"POSTGRES_PASSWORD={pw['root']}",
               PG_IMAGE, capture=True)
        for _ in range(60):
            if docker("exec", PREFIX + "pg", "pg_isready", "-U", "postgres", check=False, capture=True).returncode == 0:
                break
            time.sleep(2)
        time.sleep(3)
        # Managed services let their administrator create pgvector (Azure: azure.extensions allow-list; RDS:
        # rds_superuser). pgvector is not a trusted extension, so here the superuser installs it in template1, which
        # new databases copy; the bootstrap's CREATE EXTENSION IF NOT EXISTS then finds it.
        for sql, db in ((f"CREATE ROLE cloudadmin LOGIN CREATEDB CREATEROLE PASSWORD '{pw['admin']}'", "postgres"),
                        ("GRANT pg_signal_backend TO cloudadmin WITH ADMIN OPTION", "postgres"),
                        ("CREATE EXTENSION IF NOT EXISTS vector", "template1")):
            docker("exec", PREFIX + "pg", "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", db, "-c", sql,
                   capture=True)

        log("OIDC issuer")
        docker("run", "-d", "--name", PREFIX + "issuer", "--network", NET, "-p", f"{ISSUER_PORT}:8080",
               "-v", f"{work / 'issuer'}:/srv:ro", API_IMAGE, "python", "-m", "http.server", "8080", "-d", "/srv",
               capture=True)
        wait_http(f"{ISSUER}/.well-known/openid-configuration", "issuer")

        pg_tls = {"PGSSLMODE": "disable"}  # local only; the clouds use verify-full / require
        run_job("bootstrap-db", {**pg_tls, "ASTRA_BOOTSTRAP_DB_HOST": PREFIX + "pg",
                                 "ASTRA_BOOTSTRAP_DB_ADMIN_USER": "cloudadmin",
                                 "ASTRA_BOOTSTRAP_DB_ADMIN_PASSWORD": pw["admin"],
                                 "ASTRA_BOOTSTRAP_CONTROL_OWNER_PASSWORD": pw["owner"],
                                 "ASTRA_BOOTSTRAP_CONTROL_APP_PASSWORD": pw["app"],
                                 "ASTRA_PROVISIONER_PASSWORD": pw["prov"],
                                 "ASTRA_BOOTSTRAP_OPENBAO_DB_PASSWORD": pw["bao"]}, "bootstrap", "database")
        # Second run proves the job is idempotent.
        run_job("bootstrap-db-again", {**pg_tls, "ASTRA_BOOTSTRAP_DB_HOST": PREFIX + "pg",
                                       "ASTRA_BOOTSTRAP_DB_ADMIN_USER": "cloudadmin",
                                       "ASTRA_BOOTSTRAP_DB_ADMIN_PASSWORD": pw["admin"],
                                       "ASTRA_BOOTSTRAP_CONTROL_OWNER_PASSWORD": pw["owner"],
                                       "ASTRA_BOOTSTRAP_CONTROL_APP_PASSWORD": pw["app"],
                                       "ASTRA_PROVISIONER_PASSWORD": pw["prov"],
                                       "ASTRA_BOOTSTRAP_OPENBAO_DB_PASSWORD": pw["bao"]}, "bootstrap", "database")

        log("OpenBao on PostgreSQL storage")
        bao_config = {"ui": False, "log_format": "json",
                      "storage": {"postgresql": {"connection_url": f"postgres://astra_openbao:{pw['bao']}@{PREFIX}pg:5432/astra_openbao?sslmode=disable",
                                                 "ha_enabled": "true"}},
                      "listener": [{"tcp": {"address": "0.0.0.0:8200", "tls_disable": True}}],
                      "api_addr": f"http://{PREFIX}openbao:8200", "cluster_addr": "http://127.0.0.1:8201"}
        docker("run", "-d", "--name", PREFIX + "openbao", "--network", NET, "-e",
               f"BAO_LOCAL_CONFIG={json.dumps(bao_config)}", BAO_IMAGE, "server", capture=True)
        vault_url = f"http://{PREFIX}openbao:8200"
        sink = {"ASTRA_VAULT_URL": vault_url, "ASTRA_BOOTSTRAP_SECRET_STORE": "local-directory",
                "ASTRA_BOOTSTRAP_SECRET_DIR": "/secrets", "ASTRA_BOOTSTRAP_KEY_SHARES": "3",
                "ASTRA_BOOTSTRAP_KEY_THRESHOLD": "2"}
        run_job("bootstrap-bao", sink, "bootstrap", "openbao", mounts=[f"{bao_secrets}:/secrets"])
        run_job("bootstrap-bao-again", sink, "bootstrap", "openbao", mounts=[f"{bao_secrets}:/secrets"])
        vault_token = (bao_secrets / "openbao-api-token").read_text(encoding="utf-8")
        run_job("renew-token", {"ASTRA_VAULT_URL": vault_url, "ASTRA_VAULT_TOKEN": vault_token},
                "bootstrap", "renew-token")

        regions = {"regions": [{"code": "rehearsal", "name": "Rehearsal region", "jurisdiction": "local",
                                "tenant_db": {"host": PREFIX + "pg", "port": 5432}, "model_endpoints": {}}]}
        platform_env = {
            **pg_tls,
            "ASTRA_ENVIRONMENT": "rehearsal",
            "ASTRA_CONTROL_DB_URL": f"postgresql+psycopg://astra_control_app:{pw['app']}@{PREFIX}pg:5432/astra_control",
            "ASTRA_CONTROL_DB_OWNER_URL": f"postgresql+psycopg://astra_control_owner:{pw['owner']}@{PREFIX}pg:5432/astra_control",
            "ASTRA_PROVISIONER_PASSWORD": pw["prov"],
            "ASTRA_VAULT_URL": vault_url,
            "ASTRA_VAULT_TOKEN": vault_token,
            "ASTRA_OIDC_ISSUERS": ISSUER,
            "ASTRA_BOOTSTRAP_ADMIN_EMAILS": admin_email,
            "ASTRA_REGIONS_YAML": json.dumps(regions),
            "ASTRA_CORS_ORIGINS": f"http://localhost:{WEB_PORT}",
            "ASTRA_JOB_WORKERS": "0",
        }
        run_job("migrate", platform_env, "migrate")

        def service(name: str, image: str, env: dict[str, str], *cmd: str, ports: list[str] | None = None,
                    volumes: list[str] | None = None) -> None:
            c = ["run", "-d", "--name", PREFIX + name, "--network", NET, "--read-only", "--cap-drop", "ALL"]
            for k, v in env.items():
                c += ["-e", f"{k}={v}"]
            for p in ports or []:
                c += ["-p", p]
            for v in volumes or []:
                c += ["-v", v]
            docker(*c, image, *cmd, capture=True)

        docker("volume", "create", PREFIX + "data", capture=True)
        service("api", API_IMAGE, {**platform_env, "ASTRA_FORWARDED_ALLOW_IPS": "*"}, "api",
                volumes=[f"{PREFIX}data:/data"])
        service("worker", API_IMAGE, {**platform_env, "ASTRA_WORKER_THREADS": "2"}, "worker",
                volumes=[f"{PREFIX}data:/data"])
        service("web", WEB_IMAGE, {"ASTRA_OIDC_AUTHORITY": ISSUER, "ASTRA_OIDC_CLIENT_ID": "astra-web",
                                   "ASTRA_ALLOW_INSECURE_OIDC": "1",
                                   "ASTRA_API_UPSTREAM": f"http://{PREFIX}api:8000"},
                ports=[f"{WEB_PORT}:8080"])
        base = f"http://localhost:{WEB_PORT}"
        wait_http(f"{base}/api/v1/health", "API through the web tier")

        log("smoke test")
        smoke = subprocess.call([sys.executable, str(ROOT / "tools" / "smoke" / "smoke.py"), base, "--allow-http",
                                 "--oidc-issuer", ISSUER])
        log("remote security tests")
        unprivileged = f"rehearsal.user+{uuid.uuid4().hex[:6]}@example.com"
        env = {**os.environ, "ASTRA_REMOTE_BASE_URL": base, "ASTRA_REMOTE_OIDC_ISSUER": ISSUER,
               "ASTRA_REMOTE_ALLOW_HTTP": "1", "ASTRA_REMOTE_TOKEN": token(key, kid, admin_email),
               "ASTRA_REMOTE_TOKEN_UNPRIVILEGED": token(key, kid, unprivileged)}
        tests = subprocess.call([sys.executable, "-m", "pytest", "tests/remote", "--confcutdir=tests/remote",
                                 "-m", "remote", "-v", "-p", "no:cacheprovider"], cwd=ROOT / "platform", env=env)
        ok = smoke == 0 and tests == 0
        log("PASSED" if ok else f"FAILED (smoke exit {smoke}, tests exit {tests})")
        return 0 if ok else 1
    finally:
        if args.keep:
            log(f"kept running: {PREFIX}* containers, web on http://localhost:{WEB_PORT}, secrets in {work}")
        else:
            if not ok:
                for n in ("api", "worker", "web"):
                    out = docker("logs", "--tail", "40", PREFIX + n, check=False, capture=True)
                    print(f"----- {n} logs -----\n{out.stdout}{out.stderr}")
            cleanup()
            docker("volume", "rm", PREFIX + "data", check=False, capture=True)
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
