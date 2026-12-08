"""Container health check for the API image (Docker HEALTHCHECK; the clouds use their own probes).

Role "api": GET /api/v1/health must answer 200 (it answers 200 with status "degraded" when a dependency is
down, so a dependency outage does not restart the API). Other roles have no listener: healthy while running.
"""

from __future__ import annotations

import os
import sys
import urllib.request
from pathlib import Path

tmp_dir = os.environ.get("TMPDIR", "/tmp")  # noqa: S108 - the entrypoint writes the role here
role_file = Path(tmp_dir) / "astra" / "role"
role = role_file.read_text(encoding="utf-8").strip() if role_file.exists() else "api"
if role != "api":
    sys.exit(0)
port = os.environ.get("ASTRA_API_PORT", "8000")
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=5) as r:
        sys.exit(0 if r.status == 200 else 1)
except Exception as e:
    print(f"health check failed: {type(e).__name__}", file=sys.stderr)
    sys.exit(1)
