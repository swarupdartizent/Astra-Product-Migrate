"""HTTP-level security tests against a deployed Astra Migrate (E01.F1.S3: "a customer-account deployment passes
the same security tests as the shared service").

These are the checks of tests/test_access.py and the access rules that can be made from outside a deployment,
over its public URL, with no database or vault access. Skipped (with the reason shown) unless
ASTRA_REMOTE_BASE_URL is set. From the platform folder:

    ASTRA_REMOTE_BASE_URL=https://migrate.customer.example \\
    ASTRA_REMOTE_OIDC_ISSUER=https://login.microsoftonline.com/<tenant>/v2.0 \\
    python -m pytest tests/remote --confcutdir=tests/remote -m remote -v

(--confcutdir keeps the local-stack fixtures of tests/conftest.py out, so no local stack is needed.)

Optional settings:
  ASTRA_REMOTE_OIDC_ISSUER     an issuer the deployment trusts: forged tokens then claim it and its real key id,
                               so they fail only on their signature (the strongest outside test)
  ASTRA_REMOTE_AUDIENCE        the audience the deployment requires (default astra-api)
  ASTRA_REMOTE_TOKEN           a real access token from the customer's identity provider, any user: proves real
                               tokens are accepted, so the rejections below are not a blanket refusal, and lets
                               tampering with a genuine token be tested
  ASTRA_REMOTE_TOKEN_UNPRIVILEGED  a real token of a user without the audit-verify permission
  ASTRA_REMOTE_ALLOW_HTTP=1    local stacks without TLS (TLS and HSTS tests are skipped)

What cannot be tested from outside, and stays covered by the integration suite against the real services:
tenant database isolation, crypto-shredding, write-once audit triggers, role scope rules.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

BASE = os.environ.get("ASTRA_REMOTE_BASE_URL", "").rstrip("/")
ISSUER = os.environ.get("ASTRA_REMOTE_OIDC_ISSUER", "").rstrip("/")
AUDIENCE = os.environ.get("ASTRA_REMOTE_AUDIENCE", "astra-api")
REAL_TOKEN = os.environ.get("ASTRA_REMOTE_TOKEN", "")
UNPRIVILEGED_TOKEN = os.environ.get("ASTRA_REMOTE_TOKEN_UNPRIVILEGED", "")
ALLOW_HTTP = os.environ.get("ASTRA_REMOTE_ALLOW_HTTP") == "1"

pytestmark = [
    pytest.mark.remote,
    pytest.mark.skipif(not BASE, reason="ASTRA_REMOTE_BASE_URL is not set: no deployed instance to test"),
]

# Endpoints that are public by design. Everything else in the OpenAPI document must refuse anonymous callers.
PUBLIC = {
    ("GET", "/api/v1/health"),        # liveness/readiness; names components, never values
    ("GET", "/api/v1/openapi.json"),
    ("GET", "/api/v1/docs"),
    ("GET", "/api/v1/docs/oauth2-redirect"),
}
# Endpoints called by machines with their own credential (not a user token), checked by the handler after the
# request body is validated: an anonymous caller with an empty body gets 422 (refused before any data is read).
OWN_CREDENTIAL = {
    ("POST", "/api/v1/digital-workers/{worker_id}/telemetry"),  # digital worker token
}
FOREIGN_ORIGIN = "https://attacker.invalid"


@pytest.fixture(scope="module")
def http() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=BASE, timeout=20, follow_redirects=False) as c:
        yield c


@pytest.fixture(scope="module")
def trusted_kid(http: httpx.Client) -> str | None:
    """A key id the trusted issuer really publishes (forged tokens then fail on the signature alone)."""
    if not ISSUER:
        return None
    meta = httpx.get(f"{ISSUER}/.well-known/openid-configuration", timeout=20, follow_redirects=True).json()
    keys = httpx.get(meta["jwks_uri"], timeout=20, follow_redirects=True).json()["keys"]
    return next((k["kid"] for k in keys if k.get("use", "sig") == "sig" and "kid" in k), None)


@pytest.fixture(scope="module")
def trusted_jwk(trusted_kid: str | None) -> dict[str, Any] | None:
    if not ISSUER or not trusted_kid:
        return None
    meta = httpx.get(f"{ISSUER}/.well-known/openid-configuration", timeout=20, follow_redirects=True).json()
    keys = httpx.get(meta["jwks_uri"], timeout=20, follow_redirects=True).json()["keys"]
    return dict(next(k for k in keys if k.get("kid") == trusted_kid))


def _forge(kid: str | None, *, issuer: str | None = None, audience: str | None = None, expires_in: int = 300,
           key: Any = None, alg: str = "RS256") -> str:
    now = int(time.time())
    claims = {"iss": issuer or ISSUER or "https://issuer.invalid", "sub": "remote-test-" + uuid.uuid4().hex,
              "aud": audience or AUDIENCE, "iat": now, "exp": now + expires_in, "auth_time": now,
              "email": "remote.test@example.com", "email_verified": True, "amr": ["pwd", "mfa"]}
    headers = {"kid": kid} if kid else {}
    if alg == "none":
        return jwt.encode(claims, key=None, algorithm="none", headers=headers)  # type: ignore[arg-type]
    return jwt.encode(claims, key or rsa.generate_private_key(public_exponent=65537, key_size=2048), algorithm=alg,
                      headers=headers)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _assert_401(r: httpx.Response, problem: str = "/problems/invalid-token") -> None:
    assert r.status_code == 401, f"{r.request.method} {r.request.url.path}: {r.status_code} {r.text[:200]}"
    assert r.headers.get("www-authenticate", "").startswith("Bearer"), "no Bearer challenge"
    assert r.json().get("type") == problem, r.text[:200]


# ---------------------------------------------------------------- tokens (as in tests/test_access.py)

def test_no_token_is_401(http: httpx.Client) -> None:
    _assert_401(http.get("/api/v1/me"), "/problems/unauthenticated")


@pytest.mark.parametrize("case", ["garbage", "unsigned", "wrong_key", "expired", "wrong_audience",
                                  "untrusted_issuer", "hs256_with_public_key"])
def test_invalid_tokens_are_rejected(http: httpx.Client, trusted_kid: str | None,
                                     trusted_jwk: dict[str, Any] | None, case: str) -> None:
    if case == "hs256_with_public_key":
        if trusted_jwk is None:
            pytest.skip("ASTRA_REMOTE_OIDC_ISSUER not set: no public key to attempt algorithm confusion with")
        # Classic confusion attack: HMAC-sign with the issuer's public key material as the shared secret.
        now = int(time.time())
        header = _b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": trusted_kid}).encode())
        payload = _b64(json.dumps({"iss": ISSUER, "sub": "x", "aud": AUDIENCE, "iat": now, "exp": now + 300}).encode())
        public = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(trusted_jwk))
        secret = public.public_bytes(serialization.Encoding.PEM,  # type: ignore[union-attr]
                                     serialization.PublicFormat.SubjectPublicKeyInfo)
        sig = _b64(hmac.new(secret, f"{header}.{payload}".encode(), hashlib.sha256).digest())
        token = f"{header}.{payload}.{sig}"
    else:
        makers: dict[str, Callable[[], str]] = {
            "garbage": lambda: "not-a-token",
            "unsigned": lambda: _forge(trusted_kid, alg="none"),
            "wrong_key": lambda: _forge(trusted_kid),
            "expired": lambda: _forge(trusted_kid, expires_in=-3600),
            "wrong_audience": lambda: _forge(trusted_kid, audience="some-other-api"),
            "untrusted_issuer": lambda: _forge(trusted_kid, issuer="https://evil.invalid"),
        }
        token = makers[case]()
    _assert_401(http.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}))


def test_real_token_is_accepted_and_tampering_is_rejected(http: httpx.Client) -> None:
    if not REAL_TOKEN:
        pytest.skip("ASTRA_REMOTE_TOKEN not set: needs a real token from the customer's identity provider")
    ok = http.get("/api/v1/me", headers={"Authorization": f"Bearer {REAL_TOKEN}"})
    assert ok.status_code in (200, 403), f"a genuine token was refused: {ok.status_code} {ok.text[:200]}"
    header, payload, sig = REAL_TOKEN.split(".")
    claims = json.loads(_unb64(payload))
    # 1. Changed claim, original signature.
    claims_t = {**claims, "email": "someone.else@example.com", "sub": claims.get("sub", "") + "x"}
    tampered = f"{header}.{_b64(json.dumps(claims_t).encode())}.{sig}"
    _assert_401(http.get("/api/v1/me", headers={"Authorization": f"Bearer {tampered}"}))
    # 2. Same claims, algorithm switched to none, signature dropped.
    h = json.loads(_unb64(header))
    none_token = f"{_b64(json.dumps({**h, 'alg': 'none'}).encode())}.{payload}."
    _assert_401(http.get("/api/v1/me", headers={"Authorization": f"Bearer {none_token}"}))
    # 3. Extended lifetime, original signature.
    claims_x = {**claims, "exp": int(time.time()) + 365 * 86400}
    extended = f"{header}.{_b64(json.dumps(claims_x).encode())}.{sig}"
    _assert_401(http.get("/api/v1/me", headers={"Authorization": f"Bearer {extended}"}))


# ---------------------------------------------------------------- no data without authentication

def _operations(http: httpx.Client) -> list[tuple[str, str]]:
    r = http.get("/api/v1/openapi.json")
    assert r.status_code == 200, "the OpenAPI document is needed to enumerate the API"
    ops = []
    for path, item in r.json()["paths"].items():
        for method in item:
            if method.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                ops.append((method.upper(), path))
    assert len(ops) > 50, f"only {len(ops)} operations found"
    return ops


def _concrete(path: str) -> str:
    # Random ids for every path parameter: an existing route, never an existing record.
    return re.sub(r"\{[^}]+\}", lambda _m: str(uuid.uuid4()), path)


def test_every_non_public_operation_refuses_anonymous_callers(http: httpx.Client) -> None:
    failures = []
    checked = 0
    for method, path in _operations(http):
        if (method, path) in PUBLIC:
            continue
        r = http.request(method, _concrete(path), json={} if method in ("POST", "PUT", "PATCH") else None)
        checked += 1
        allowed = (401, 422) if (method, path) in OWN_CREDENTIAL else (401,)
        if r.status_code not in allowed:
            failures.append(f"{method} {path}: {r.status_code}")
    listing = "\n".join(failures)
    assert not failures, f"{len(failures)} of {checked} operations answered an anonymous caller:\n{listing}"


def test_forged_token_reads_no_tenant_data(http: httpx.Client, trusted_kid: str | None) -> None:
    h = {"Authorization": f"Bearer {_forge(trusted_kid)}"}
    lists = [p for m, p in _operations(http) if m == "GET" and "{" not in p and (m, p) not in PUBLIC]
    failures = [f"GET {p}: {r.status_code}" for p in lists if (r := http.get(p, headers=h)).status_code != 401]
    assert not failures, "\n".join(failures)


def test_audit_verify_requires_permission(http: httpx.Client, trusted_kid: str | None) -> None:
    _assert_401(http.post("/api/v1/audit/verify"), "/problems/unauthenticated")
    _assert_401(http.post("/api/v1/audit/verify", headers={"Authorization": f"Bearer {_forge(trusted_kid)}"}))
    if not UNPRIVILEGED_TOKEN:
        pytest.skip("ASTRA_REMOTE_TOKEN_UNPRIVILEGED not set: 403 for a signed-in user without the permission "
                    "not tested (anonymous and forged callers were refused)")
    r = http.post("/api/v1/audit/verify", headers={"Authorization": f"Bearer {UNPRIVILEGED_TOKEN}"})
    assert r.status_code == 403, f"{r.status_code} {r.text[:200]}"


# ---------------------------------------------------------------- browser-facing protections

def test_cors_does_not_allow_foreign_origins(http: httpx.Client) -> None:
    pre = http.options("/api/v1/me", headers={"Origin": FOREIGN_ORIGIN, "Access-Control-Request-Method": "GET",
                                              "Access-Control-Request-Headers": "authorization"})
    assert pre.headers.get("access-control-allow-origin") not in ("*", FOREIGN_ORIGIN)
    assert pre.headers.get("access-control-allow-credentials", "").lower() != "true" or \
        pre.headers.get("access-control-allow-origin") is None
    r = http.get("/api/v1/health", headers={"Origin": FOREIGN_ORIGIN})
    assert r.headers.get("access-control-allow-origin") not in ("*", FOREIGN_ORIGIN)


@pytest.mark.parametrize("path", ["/", "/api/v1/health", "/api/v1/me"])
def test_security_headers(http: httpx.Client, path: str) -> None:
    h = http.get(path).headers
    assert h.get("x-content-type-options") == "nosniff"
    csp = h.get("content-security-policy", "")
    assert "default-src" in csp and "'unsafe-eval'" not in csp, csp
    assert "frame-ancestors 'none'" in csp or h.get("x-frame-options", "").upper() == "DENY"
    assert h.get("referrer-policy"), "no Referrer-Policy"
    assert not re.search(r"\d", h.get("server", "")), f"Server header discloses a version: {h.get('server')}"
    assert "x-powered-by" not in h
    if not ALLOW_HTTP:
        assert "max-age=" in h.get("strict-transport-security", ""), "no HSTS"


def test_csp_blocks_inline_script(http: httpx.Client) -> None:
    csp = http.get("/").headers.get("content-security-policy", "")
    script_src = next((d for d in csp.split(";") if d.strip().startswith("script-src")), "")
    assert script_src and "'unsafe-inline'" not in script_src, csp


def test_https_only() -> None:
    if ALLOW_HTTP or not BASE.startswith("https://"):
        pytest.skip("ASTRA_REMOTE_ALLOW_HTTP=1: TLS not tested")
    host = httpx.URL(BASE).host
    try:
        r = httpx.get(f"http://{host}/api/v1/me", timeout=20, follow_redirects=False)
    except httpx.ConnectError:
        return  # port 80 closed
    assert r.status_code in (301, 302, 307, 308) and r.headers["location"].startswith("https://"), r.status_code


def test_errors_do_not_leak_internals(http: httpx.Client) -> None:
    for r in (http.get("/api/v1/does-not-exist"), http.get("/api/v1/me", headers={"Authorization": "Bearer a.b.c"})):
        body = r.text.lower()
        assert "traceback" not in body and "sqlalchemy" not in body and "psycopg" not in body, body[:300]
