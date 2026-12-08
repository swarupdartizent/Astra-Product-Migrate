"""Smoke test for a deployed Astra Migrate (E01.F1.S3): is this deployment up, reachable and locked down?

    python tools/smoke/smoke.py https://migrate.customer.example --oidc-issuer https://login.example/tenant/v2.0

Checks, in order: TLS (https only, plain http redirected, TLS 1.2+ with a trusted certificate), the web app is
served and configured, the API health and readiness, the OIDC provider's discovery and keys, that API calls
without a token are refused with 401, security headers, and CORS. Exit code 0 when every check passes, 1 when any
fails, 2 on bad arguments. Uses the standard library and httpx (a platform dependency).

For a local stack without TLS add --allow-http (the TLS and HSTS checks are then skipped, and say so).
"""

from __future__ import annotations

import argparse
import re
import socket
import ssl
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

PROTECTED = ["/api/v1/me", "/api/v1/tenants", "/api/v1/audit", "/api/v1/users", "/api/v1/jobs", "/api/v1/programmes"]
FOREIGN_ORIGIN = "https://smoke-test.invalid"


@dataclass
class Result:
    name: str
    ok: bool | None  # None: skipped
    detail: str = ""


@dataclass
class Smoke:
    base: str
    issuer: str | None
    allow_http: bool
    allow_degraded: bool
    timeout: float
    results: list[Result] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.http = httpx.Client(timeout=self.timeout, follow_redirects=False,
                                 headers={"User-Agent": "astra-smoke/1"})

    # -------------------------------------------------------------- helpers
    def url(self, path: str) -> str:
        return urljoin(self.base.rstrip("/") + "/", path.lstrip("/"))

    def check(self, name: str, fn: Callable[[], str | None]) -> None:
        try:
            detail = fn()
            self.results.append(Result(name, True, detail or ""))
        except Skip as e:
            self.results.append(Result(name, None, str(e)))
        except AssertionError as e:
            self.results.append(Result(name, False, str(e) or "assertion failed"))
        except httpx.HTTPError as e:
            self.results.append(Result(name, False, f"{type(e).__name__}: {e}"))
        except (OSError, ssl.SSLError) as e:
            self.results.append(Result(name, False, f"{type(e).__name__}: {e}"))

    # -------------------------------------------------------------- checks
    def tls(self) -> str:
        parts = urlsplit(self.base)
        if parts.scheme != "https":
            if self.allow_http:
                raise Skip("base URL is http (--allow-http): TLS not checked")
            raise AssertionError("base URL must be https://")
        host, port = parts.hostname or "", parts.port or 443
        ctx = ssl.create_default_context()  # verifies the chain and the host name
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        with socket.create_connection((host, port), timeout=self.timeout) as raw, \
                ctx.wrap_socket(raw, server_hostname=host) as s:
            version, cert = s.version(), s.getpeercert() or {}
        expires = cert.get("notAfter")
        days = (ssl.cert_time_to_seconds(str(expires)) - time.time()) / 86400 if expires else None
        assert days is None or days > 14, f"certificate expires in {days:.0f} days"
        # A TLS 1.1 handshake must fail.
        old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        old.check_hostname, old.verify_mode = False, ssl.CERT_NONE
        try:
            old.minimum_version = old.maximum_version = ssl.TLSVersion.TLSv1_1
            with socket.create_connection((host, port), timeout=self.timeout) as raw, \
                    old.wrap_socket(raw, server_hostname=host):
                raise AssertionError("server accepted a TLS 1.1 handshake")
        except (ssl.SSLError, ValueError, ConnectionResetError):
            pass  # refused (or this client cannot even offer TLS 1.1): fine
        return f"{version}, certificate valid for {days:.0f} more days" if days else str(version)

    def http_redirects(self) -> str:
        parts = urlsplit(self.base)
        if parts.scheme != "https":
            raise Skip("base URL is http (--allow-http)")
        plain = f"http://{parts.hostname}/"
        try:
            r = self.http.get(plain)
        except httpx.ConnectError:
            return "port 80 closed"
        assert r.status_code in (301, 302, 307, 308), f"http:// answered {r.status_code}, expected a redirect"
        loc = r.headers.get("location", "")
        assert loc.startswith("https://"), f"http:// redirects to {loc!r}, not https"
        return f"{r.status_code} -> {loc}"

    def web_app(self) -> str:
        r = self.http.get(self.url("/"))
        assert r.status_code == 200, f"GET / answered {r.status_code}"
        assert "text/html" in r.headers.get("content-type", ""), "GET / is not HTML"
        assert 'id="root"' in r.text, "page has no application root element"
        scripts = re.findall(r'<script[^>]+src="([^"]+)"', r.text)
        assert scripts, "page loads no script"
        js = self.http.get(self.url(scripts[0]))
        assert js.status_code == 200, f"{scripts[0]} answered {js.status_code}"
        assert "__ASTRA_OIDC_" not in js.text, "web app sign-in settings were not filled in at start-up"
        deep = self.http.get(self.url("/projects/does-not-exist"))
        assert deep.status_code == 200 and 'id="root"' in deep.text, "client-side routes are not served"
        return f"index and {scripts[0]} served"

    def health(self) -> str:
        r = self.http.get(self.url("/api/v1/health"))
        assert r.status_code == 200, f"/api/v1/health answered {r.status_code}"
        body = r.json()
        failed = [f"{c['name']} ({c.get('detail') or 'fail'})" for c in body.get("checks", []) if c["status"] != "ok"]
        names = ", ".join(c["name"] for c in body.get("checks", []))
        if failed and not self.allow_degraded:
            raise AssertionError(f"version {body.get('version')}, degraded: {', '.join(failed)}")
        return f"version {body.get('version')}, status {body.get('status')} [{names}]"

    def oidc(self) -> str:
        if not self.issuer:
            raise Skip("no --oidc-issuer given")
        iss = self.issuer.rstrip("/")
        r = self.http.get(f"{iss}/.well-known/openid-configuration", follow_redirects=True)
        assert r.status_code == 200, f"discovery answered {r.status_code}"
        meta = r.json()
        assert meta.get("issuer", "").rstrip("/") == iss, f"discovery issuer {meta.get('issuer')!r} != {iss!r}"
        jwks = self.http.get(meta["jwks_uri"], follow_redirects=True)
        assert jwks.status_code == 200 and jwks.json().get("keys"), "JWKS has no keys"
        return f"issuer ok, {len(jwks.json()['keys'])} signing keys"

    def unauthenticated(self) -> str:
        for path in PROTECTED:
            r = self.http.get(self.url(path))
            assert r.status_code == 401, f"GET {path} without a token answered {r.status_code}, expected 401"
            assert r.headers.get("www-authenticate", "").lower().startswith("bearer"), f"{path}: no Bearer challenge"
        bad = self.http.get(self.url("/api/v1/me"), headers={"Authorization": "Bearer not-a-token"})
        assert bad.status_code == 401, f"a malformed token answered {bad.status_code}"
        return f"{len(PROTECTED) + 1} requests refused with 401"

    def headers(self) -> str:
        https = self.base.startswith("https://")
        problems: list[str] = []
        for path in ("/", "/api/v1/health"):
            h = self.http.get(self.url(path)).headers
            want = {"x-content-type-options": "nosniff", "referrer-policy": None, "content-security-policy": None}
            if https:
                want["strict-transport-security"] = "max-age="
            for k, v in want.items():
                if k not in h or (v and v not in h[k].lower()):
                    problems.append(f"{path}: {k} missing or wrong")
            csp = h.get("content-security-policy", "")
            if h.get("x-frame-options", "").upper() not in ("DENY", "SAMEORIGIN") and "frame-ancestors" not in csp:
                problems.append(f"{path}: framing not restricted")
            if re.search(r"\d", h.get("server", "")):
                problems.append(f"{path}: Server header discloses a version ({h['server']})")
        assert not problems, "; ".join(problems)
        return "HSTS, nosniff, CSP, framing, referrer policy" if https else "nosniff, CSP, framing (HSTS not checked)"

    def cors(self) -> str:
        r = self.http.options(self.url("/api/v1/me"), headers={
            "Origin": FOREIGN_ORIGIN, "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization"})
        allowed = r.headers.get("access-control-allow-origin")
        assert allowed not in ("*", FOREIGN_ORIGIN), f"preflight from a foreign origin allowed ({allowed})"
        g = self.http.get(self.url("/api/v1/health"), headers={"Origin": FOREIGN_ORIGIN})
        assert g.headers.get("access-control-allow-origin") not in ("*", FOREIGN_ORIGIN), "foreign origin allowed"
        return "foreign origins not allowed"

    def run(self) -> bool:
        for name, fn in [("TLS", self.tls), ("http redirects to https", self.http_redirects),
                         ("web app served", self.web_app), ("API health and readiness", self.health),
                         ("OIDC discovery", self.oidc), ("unauthenticated calls refused", self.unauthenticated),
                         ("security headers", self.headers), ("CORS", self.cors)]:
            self.check(name, fn)
        width = max(len(r.name) for r in self.results)
        for r in self.results:
            mark = "PASS" if r.ok else ("SKIP" if r.ok is None else "FAIL")
            print(f"{mark}  {r.name.ljust(width)}  {r.detail}")
        failed = [r for r in self.results if r.ok is False]
        print(f"\n{len(self.results) - len(failed)} of {len(self.results)} checks passed or skipped; "
              f"{len(failed)} failed" if failed else f"\nall checks passed ({self.base})")
        return not failed


class Skip(Exception):
    pass


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Smoke test for a deployed Astra Migrate")
    p.add_argument("base_url", help="URL users open, e.g. https://migrate.customer.example")
    p.add_argument("--oidc-issuer", help="the OIDC issuer the deployment trusts")
    p.add_argument("--allow-http", action="store_true", help="local stacks without TLS")
    p.add_argument("--allow-degraded", action="store_true", help="pass even if a health check reports a failure")
    p.add_argument("--timeout", type=float, default=15.0)
    a = p.parse_args(argv)
    if not re.match(r"^https?://", a.base_url):
        p.error("base_url must start with https:// (or http:// with --allow-http)")
    return 0 if Smoke(a.base_url, a.oidc_issuer, a.allow_http, a.allow_degraded, a.timeout).run() else 1


if __name__ == "__main__":
    sys.exit(main())
