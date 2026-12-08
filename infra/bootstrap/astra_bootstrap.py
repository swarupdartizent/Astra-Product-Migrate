"""First-time set-up of a customer-cloud deployment, run inside the private network as a one-off job.

    python astra_bootstrap.py database      database roles, databases and the vector extension
    python astra_bootstrap.py openbao       initialise OpenBao, mount engines, write the API policy and token
    python astra_bootstrap.py renew-token   renew the API's periodic OpenBao token (scheduled daily)

Ships in the API image (`astra-entrypoint bootstrap <command>`). Idempotent: every step checks before it acts, so
re-running after a partial failure is safe. It is the cloud counterpart of `tools/dev.py up` and creates the same
roles and policy (keep the two in step).

Secrets it creates (the OpenBao recovery keys and root token, the API's OpenBao token) are written to the
deployment's cloud secret store, never printed:
  ASTRA_BOOTSTRAP_SECRET_STORE=azure-keyvault   ASTRA_BOOTSTRAP_KEYVAULT_NAME, managed identity (AZURE_CLIENT_ID)
  ASTRA_BOOTSTRAP_SECRET_STORE=aws-secretsmanager  ASTRA_BOOTSTRAP_SECRET_ID_<NAME> (secret ARNs), task role
  ASTRA_BOOTSTRAP_SECRET_STORE=local-directory  ASTRA_BOOTSTRAP_SECRET_DIR (local rehearsal only)

Dependencies: the standard library, psycopg and httpx (both in the API image).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import sys
import time
from typing import Any

import httpx

# ------------------------------------------------------------------ names shared with the platform
CONTROL_DB = "astra_control"
CONTROL_OWNER = "astra_control_owner"
CONTROL_APP = "astra_control_app"  # granted table rights by migration 0002
PROVISIONER = "astra_provisioner"  # settings.provisioner_user default
OPENBAO_DB = "astra_openbao"
OPENBAO_ROLE = "astra_openbao"
KV_MOUNT = "astra-kv"  # astra_migrate.vault.KV_MOUNT
API_POLICY_NAME = "astra-api"
# Least-privilege policy for the platform API (same as tools/dev.py).
API_POLICY = """
path "transit/keys/tenant-*"          { capabilities = ["create", "read", "update", "delete"] }
path "transit/keys/tenant-*/config"   { capabilities = ["update"] }
path "transit/keys/tenant-*/rotate"   { capabilities = ["update"] }
path "transit/encrypt/tenant-*"       { capabilities = ["update"] }
path "transit/decrypt/tenant-*"       { capabilities = ["update"] }
path "transit/datakey/plaintext/tenant-*" { capabilities = ["update"] }
path "transit/keys/platform-*"        { capabilities = ["create", "read", "update"] }
path "transit/sign/platform-*"        { capabilities = ["update"] }
path "transit/verify/platform-*"      { capabilities = ["update"] }
path "astra-kv/data/*"                { capabilities = ["create", "read", "update", "delete"] }
path "astra-kv/metadata/*"            { capabilities = ["read", "list", "delete"] }
path "astra-kv/destroy/*"             { capabilities = ["update"] }
"""
API_TOKEN_PERIOD = "768h"  # noqa: S105 - renewed daily by `renew-token`; expires only after 32 days without renewal

# Secret names in the cloud secret store (Key Vault secret names / Secrets Manager ids via env).
SECRET_OPENBAO_INIT = "openbao-init"  # noqa: S105 - a secret name, not a secret
SECRET_API_TOKEN = "openbao-api-token"  # noqa: S105 - a secret name, not a secret


def log(msg: str) -> None:
    print(f"[bootstrap] {msg}", flush=True)


class BootstrapError(RuntimeError):
    pass


def env(name: str, default: str | None = None) -> str:
    v = os.environ.get(name, default)
    if v is None or v == "":
        raise BootstrapError(f"environment variable {name} is required")
    return v


# ================================================================== database

def cmd_database() -> None:
    import psycopg
    from psycopg import sql

    host, port = env("ASTRA_BOOTSTRAP_DB_HOST"), int(env("ASTRA_BOOTSTRAP_DB_PORT", "5432"))
    admin_user = env("ASTRA_BOOTSTRAP_DB_ADMIN_USER")
    passwords = {
        CONTROL_OWNER: env("ASTRA_BOOTSTRAP_CONTROL_OWNER_PASSWORD"),
        CONTROL_APP: env("ASTRA_BOOTSTRAP_CONTROL_APP_PASSWORD"),
        PROVISIONER: env("ASTRA_PROVISIONER_PASSWORD"),
        OPENBAO_ROLE: env("ASTRA_BOOTSTRAP_OPENBAO_DB_PASSWORD"),
    }
    attrs = {CONTROL_OWNER: "LOGIN", CONTROL_APP: "LOGIN", PROVISIONER: "LOGIN CREATEDB CREATEROLE",
             OPENBAO_ROLE: "LOGIN"}

    def connect(dbname: str) -> psycopg.Connection[Any]:
        # TLS mode and CA come from PGSSLMODE / PGSSLROOTCERT (set by the IaC to verify-full).
        return psycopg.connect(host=host, port=port, dbname=dbname, user=admin_user,
                               password=env("ASTRA_BOOTSTRAP_DB_ADMIN_PASSWORD"), autocommit=True,
                               connect_timeout=10, application_name="astra-bootstrap")

    admin_db = env("ASTRA_BOOTSTRAP_DB_ADMIN_DATABASE", "postgres")
    with connect(admin_db) as c:
        version = c.execute("SHOW server_version_num").fetchone()
        log(f"connected to PostgreSQL {version[0] if version else '?'} at {host}:{port} as {admin_user}")
        # Managed services give the administrator CREATEROLE, not SUPERUSER. From PostgreSQL 16 a role created by
        # a CREATEROLE user must be granted back with SET before that user can make it a database owner.
        c.execute("SET createrole_self_grant = 'set'")
        for role, pw in passwords.items():
            exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
            verb = "ALTER ROLE {} WITH {} PASSWORD {}" if exists else "CREATE ROLE {} WITH {} PASSWORD {}"
            c.execute(sql.SQL(verb).format(sql.Identifier(role), sql.SQL(attrs[role]), sql.Literal(pw)))
            if exists:
                _try(c, sql.SQL("GRANT {} TO CURRENT_USER WITH SET TRUE").format(sql.Identifier(role)),
                     f"re-grant {role} to the administrator")
            log(f"role {role}: {'updated' if exists else 'created'}")

        for db, owner in ((CONTROL_DB, CONTROL_OWNER), (OPENBAO_DB, OPENBAO_ROLE)):
            if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,)).fetchone():
                c.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(db), sql.Identifier(owner)))
                log(f"database {db}: created (owner {owner})")
            c.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(db)))
        c.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(CONTROL_DB),
                                                                      sql.Identifier(CONTROL_APP)))
        # Tenant databases are created by the provisioner; its own connections go to the admin database.
        c.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(admin_db),
                                                                      sql.Identifier(PROVISIONER)))
        # DROP DATABASE ... WITH (FORCE) at tenant deletion ends the tenant's sessions.
        if not _try(c, sql.SQL("GRANT pg_signal_backend TO {}").format(sql.Identifier(PROVISIONER)),
                    "grant pg_signal_backend to the provisioner"):
            log("WARNING: tenant deletion fails while the tenant database still has open sessions")

    with connect(CONTROL_DB) as c:
        # pgvector must be allow-listed on the server (Azure: azure.extensions; Amazon RDS: available by default).
        c.execute("CREATE EXTENSION IF NOT EXISTS vector")
        v = c.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
        log(f"extension vector {v[0] if v else '?'} present in {CONTROL_DB}")
    log("database bootstrap complete; next: run the migrate job")


def _try(c: Any, stmt: Any, what: str) -> bool:
    import psycopg

    try:
        c.execute(stmt)
        return True
    except psycopg.Error as e:
        log(f"could not {what}: {e.diag.message_primary or type(e).__name__}")
        return False


# ================================================================== cloud secret stores

class SecretSink:
    def get(self, name: str) -> str | None:
        raise NotImplementedError

    def put(self, name: str, value: str) -> None:
        raise NotImplementedError


class AzureKeyVault(SecretSink):
    """Key Vault data plane over REST with the container's managed identity (Container Apps identity endpoint)."""

    API = "7.4"

    def __init__(self, vault_name: str) -> None:
        self._base = f"https://{vault_name}.vault.azure.net"
        self._http = httpx.Client(timeout=20)
        self._token: tuple[str, float] | None = None

    def _bearer(self) -> str:
        if self._token and self._token[1] > time.time() + 60:
            return self._token[0]
        endpoint, header = env("IDENTITY_ENDPOINT"), env("IDENTITY_HEADER")
        params = {"api-version": "2019-08-01", "resource": "https://vault.azure.net"}
        if os.environ.get("AZURE_CLIENT_ID"):
            params["client_id"] = os.environ["AZURE_CLIENT_ID"]
        r = self._http.get(endpoint, params=params, headers={"X-IDENTITY-HEADER": header})
        if r.status_code != 200:
            raise BootstrapError(f"managed identity token request failed with HTTP {r.status_code}")
        body = r.json()
        self._token = (body["access_token"], float(body.get("expires_on", time.time() + 300)))
        return self._token[0]

    def get(self, name: str) -> str | None:
        r = self._http.get(f"{self._base}/secrets/{name}", params={"api-version": self.API},
                           headers={"Authorization": f"Bearer {self._bearer()}"})
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise BootstrapError(f"Key Vault read of {name} failed with HTTP {r.status_code}")
        return str(r.json()["value"])

    def put(self, name: str, value: str) -> None:
        r = self._http.put(f"{self._base}/secrets/{name}", params={"api-version": self.API},
                           headers={"Authorization": f"Bearer {self._bearer()}"},
                           json={"value": value, "contentType": "text/plain",
                                 "tags": {"written-by": "astra-bootstrap"}})
        if r.status_code != 200:
            raise BootstrapError(f"Key Vault write of {name} failed with HTTP {r.status_code}: {r.text[:200]}")


class AwsSecretsManager(SecretSink):
    """Secrets Manager JSON API signed with SigV4, using the ECS task role's credentials.
    Secret ids come from ASTRA_BOOTSTRAP_SECRET_ID_<NAME> (the secrets are created empty by Terraform)."""

    def __init__(self, region: str) -> None:
        self._region = region
        self._host = f"secretsmanager.{region}.amazonaws.com"
        self._http = httpx.Client(timeout=20)

    @staticmethod
    def _secret_id(name: str) -> str:
        return env("ASTRA_BOOTSTRAP_SECRET_ID_" + name.upper().replace("-", "_"))

    def _credentials(self) -> tuple[str, str, str | None]:
        rel = os.environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI")
        if rel:
            r = self._http.get(f"http://169.254.170.2{rel}")
            if r.status_code != 200:
                raise BootstrapError(f"task role credentials request failed with HTTP {r.status_code}")
            b = r.json()
            return b["AccessKeyId"], b["SecretAccessKey"], b.get("Token")
        return env("AWS_ACCESS_KEY_ID"), env("AWS_SECRET_ACCESS_KEY"), os.environ.get("AWS_SESSION_TOKEN")

    def _call(self, target: str, payload: dict[str, Any]) -> httpx.Response:
        key_id, secret, session = self._credentials()
        body = json.dumps(payload).encode()
        now = dt.datetime.now(dt.UTC)
        amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
        headers = {"content-type": "application/x-amz-json-1.1", "host": self._host, "x-amz-date": amz_date,
                   "x-amz-target": f"secretsmanager.{target}"}
        if session:
            headers["x-amz-security-token"] = session
        signed = ";".join(sorted(headers))
        canonical = "\n".join(["POST", "/", "", *[f"{k}:{headers[k]}" for k in sorted(headers)], "", signed,
                               hashlib.sha256(body).hexdigest()])
        scope = f"{day}/{self._region}/secretsmanager/aws4_request"
        to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
        k = f"AWS4{secret}".encode()
        for part in (day, self._region, "secretsmanager", "aws4_request"):
            k = hmac.new(k, part.encode(), hashlib.sha256).digest()
        signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
        headers["authorization"] = (f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={signed}, "
                                    f"Signature={signature}")
        return self._http.post(f"https://{self._host}/", content=body, headers=headers)

    def get(self, name: str) -> str | None:
        r = self._call("GetSecretValue", {"SecretId": self._secret_id(name)})
        if r.status_code == 400 and "ResourceNotFoundException" in r.text:
            return None  # created by Terraform but no value yet
        if r.status_code != 200:
            raise BootstrapError(f"Secrets Manager read of {name} failed with HTTP {r.status_code}: {r.text[:200]}")
        return str(r.json().get("SecretString", "")) or None

    def put(self, name: str, value: str) -> None:
        r = self._call("PutSecretValue", {"SecretId": self._secret_id(name), "SecretString": value})
        if r.status_code != 200:
            raise BootstrapError(f"Secrets Manager write of {name} failed with HTTP {r.status_code}: {r.text[:200]}")


class LocalDirectory(SecretSink):
    """Rehearsal only (docs/deployment.md, "Rehearse locally"): one file per secret in a directory the operator
    owns. Never used by the cloud templates."""

    def __init__(self, path: str) -> None:
        self._dir = path
        os.makedirs(path, mode=0o700, exist_ok=True)

    def get(self, name: str) -> str | None:
        p = os.path.join(self._dir, name)
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8") as f:
            return f.read()

    def put(self, name: str, value: str) -> None:
        fd = os.open(os.path.join(self._dir, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value)


def secret_sink() -> SecretSink:
    kind = env("ASTRA_BOOTSTRAP_SECRET_STORE")
    if kind == "local-directory":
        return LocalDirectory(env("ASTRA_BOOTSTRAP_SECRET_DIR"))
    if kind == "azure-keyvault":
        return AzureKeyVault(env("ASTRA_BOOTSTRAP_KEYVAULT_NAME"))
    if kind == "aws-secretsmanager":
        return AwsSecretsManager(env("AWS_REGION"))
    raise BootstrapError(f"unknown ASTRA_BOOTSTRAP_SECRET_STORE {kind!r} "
                         "(azure-keyvault | aws-secretsmanager | local-directory)")


# ================================================================== OpenBao

class Bao:
    def __init__(self, addr: str) -> None:
        self._http = httpx.Client(base_url=addr.rstrip("/") + "/v1/", timeout=30)
        self.token: str | None = None

    def call(self, method: str, path: str, body: dict[str, Any] | None = None, token: str | None = None,
             ok: tuple[int, ...] = (200, 204)) -> dict[str, Any]:
        tok = token or self.token
        r = self._http.request(method, path, json=body, headers={"X-Vault-Token": tok} if tok else {})
        if r.status_code not in ok:
            # Response bodies of init/token calls hold secrets; only error bodies are shown.
            raise BootstrapError(f"OpenBao {method} {path} failed with HTTP {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def status(self) -> dict[str, Any]:
        return self.call("GET", "sys/seal-status")


def _wait_for_openbao(bao: Bao, timeout_s: float = 300) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    while True:
        try:
            return bao.status()
        except (httpx.HTTPError, BootstrapError) as e:
            if time.time() > deadline:
                raise BootstrapError(f"OpenBao did not answer within {timeout_s:.0f}s: {e}") from e
            log("waiting for OpenBao ...")
            time.sleep(5)


def cmd_openbao() -> None:
    sink = secret_sink()
    bao = Bao(env("ASTRA_VAULT_URL"))
    st = _wait_for_openbao(bao)
    seal_type = str(st.get("type", "shamir"))
    log(f"OpenBao {st.get('version', '?')}: seal {seal_type}, initialised {st.get('initialized')}, "
        f"sealed {st.get('sealed')}")

    init: dict[str, Any] | None = None
    if not st.get("initialized"):
        shares, threshold = int(env("ASTRA_BOOTSTRAP_KEY_SHARES", "5")), int(env("ASTRA_BOOTSTRAP_KEY_THRESHOLD", "3"))
        body = ({"secret_shares": shares, "secret_threshold": threshold} if seal_type == "shamir"
                else {"recovery_shares": shares, "recovery_threshold": threshold})
        raw = bao.call("PUT", "sys/init", body)
        init = {"seal_type": seal_type, "root_token": raw["root_token"],
                "keys_b64": raw.get("keys_base64") or [], "recovery_keys_b64": raw.get("recovery_keys_base64") or [],
                "threshold": threshold, "initialised_at": dt.datetime.now(dt.UTC).isoformat()}
        # Stored before anything else can fail: losing these would lose the vault.
        sink.put(SECRET_OPENBAO_INIT, json.dumps(init))
        log(f"OpenBao initialised; root token and {shares} key shares written to secret '{SECRET_OPENBAO_INIT}'. "
            "Hand the shares to their custodians, then delete that secret (see docs/deployment.md).")
    else:
        stored = sink.get(SECRET_OPENBAO_INIT)
        init = json.loads(stored) if stored else None

    st = bao.status()
    if st.get("sealed"):
        if seal_type != "shamir":
            raise BootstrapError("OpenBao is sealed although it uses auto-unseal: check its access to the cloud key")
        keys = (init or {}).get("keys_b64") or []
        if not keys:
            raise BootstrapError("OpenBao is sealed and no unseal keys are available: unseal it with the key "
                                 "custodians (bao operator unseal), then re-run")
        for k in keys[: int((init or {}).get("threshold", len(keys)))]:
            bao.call("PUT", "sys/unseal", {"key": k})
        log("OpenBao unsealed")

    _wait_active(bao)
    admin_token = os.environ.get("ASTRA_BOOTSTRAP_BAO_TOKEN") or (init or {}).get("root_token")
    existing = sink.get(SECRET_API_TOKEN)
    if not admin_token:
        if existing and _token_valid(bao, existing):
            log("OpenBao already configured and the API token is valid; nothing to do")
            return
        raise BootstrapError("no OpenBao administrator token: generate one with the recovery key holders "
                             "(bao operator generate-root) and pass it as ASTRA_BOOTSTRAP_BAO_TOKEN")
    bao.token = admin_token

    mounts = bao.call("GET", "sys/mounts")
    mounts = mounts.get("data", mounts)
    if "transit/" not in mounts:
        bao.call("POST", "sys/mounts/transit", {"type": "transit"})
        log("mounted transit")
    if f"{KV_MOUNT}/" not in mounts:
        bao.call("POST", f"sys/mounts/{KV_MOUNT}", {"type": "kv", "options": {"version": "2"}})
        log(f"mounted {KV_MOUNT} (kv v2)")
    bao.call("PUT", f"sys/policies/acl/{API_POLICY_NAME}", {"policy": API_POLICY})
    log(f"policy {API_POLICY_NAME} written")
    # Audit every request to a file on the container's log stream (stdout), collected by the cloud log service.
    audits = bao.call("GET", "sys/audit")
    audits = audits.get("data", audits)
    if "stdout/" not in audits:
        bao.call("PUT", "sys/audit/stdout", {"type": "file", "options": {"file_path": "stdout"}})
        log("audit device enabled (stdout)")

    if existing and _token_valid(bao, existing):
        log("API token already present and valid")
    else:
        tok = bao.call("POST", "auth/token/create", {
            "policies": [API_POLICY_NAME], "period": API_TOKEN_PERIOD, "no_parent": True, "renewable": True,
            "display_name": "astra-api"})
        sink.put(SECRET_API_TOKEN, tok["auth"]["client_token"])
        log(f"API token created (periodic, {API_TOKEN_PERIOD}) and written to secret '{SECRET_API_TOKEN}'")
    log("OpenBao bootstrap complete; next: deploy the platform services (API, worker, web) and run migrate")


def _wait_active(bao: Bao, timeout_s: float = 120) -> None:
    """After unsealing, an HA node needs a moment to take the lock and become the active node."""
    deadline = time.time() + timeout_s
    while True:
        r = bao._http.get("sys/health")
        if r.status_code == 200:
            return
        if time.time() > deadline:
            raise BootstrapError(f"OpenBao did not become active within {timeout_s:.0f}s (health HTTP {r.status_code})")
        time.sleep(2)


def _token_valid(bao: Bao, token: str) -> bool:
    try:
        bao.call("GET", "auth/token/lookup-self", token=token)
        return True
    except BootstrapError:
        return False


def cmd_renew_token() -> None:
    bao = Bao(env("ASTRA_VAULT_URL"))
    body = bao.call("PUT", "auth/token/renew-self", {}, token=env("ASTRA_VAULT_TOKEN"))
    ttl = int(body.get("auth", {}).get("lease_duration", 0))
    log(f"API token renewed; valid for another {ttl // 3600} h")


# ================================================================== main

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Astra Migrate customer-cloud bootstrap")
    p.add_argument("command", choices=["database", "openbao", "renew-token"])
    args = p.parse_args(argv)
    try:
        {"database": cmd_database, "openbao": cmd_openbao, "renew-token": cmd_renew_token}[args.command]()
    except BootstrapError as e:
        log(f"FAILED: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

