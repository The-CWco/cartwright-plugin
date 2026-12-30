#!/usr/bin/env python3
"""Read-only health check of a Cartwright checkout. Never prints a value from .env.

    doctor.py <checkout> [--url http://localhost:8000]
"""

import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

REQUIRED = ["DJANGO_SECRET_KEY", "POSTGRES_PASSWORD", "TOTP_ENCRYPTION_KEY", "CSRF_TRUSTED_ORIGINS"]
PRODUCTION = [
    "DJANGO_ALLOWED_HOSTS", "CORS_ALLOWED_ORIGINS", "FRONTEND_URL", "EMAIL_HOST", "DEFAULT_FROM_EMAIL",
    "SENTRY_DSN", "ALERT_RECIPIENTS", "RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET",
]


def read_env(path):
    values = {}
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            name, sep, value = line.strip().partition("=")
            if sep and not name.startswith("#"):
                value = value.strip()
                quoted = re.match(r"([\"'])(.*?)\1", value)
                # As Compose reads it: quotes end the value; unquoted, " #" starts a comment.
                value = quoted[2] if quoted else re.split(r"(?:^|\s)#", value)[0].strip()
                values[re.sub(r"^export\s+", "", name.strip())] = value
    return values


def env_report(env):
    """Return (level, message) rows built from key names and safe facts only."""
    rows = []
    production = env.get("DJANGO_ENV", "production") in ("production", "staging")
    for name in REQUIRED + (PRODUCTION if production else []):
        if not env.get(name):
            rows.append(("FAIL", f"{name} is not set"))
    key = env.get("RAZORPAY_KEY_ID", "")
    mode = "live" if key.startswith("rzp_live_") else "test" if key.startswith("rzp_test_") else "unknown" if key else "none"
    rows.append(("WARN" if mode == "live" and not production else "OK", f"gateway key mode: {mode}"))
    if production:
        if env.get("DJANGO_DEBUG", "").lower() == "true":
            rows.append(("FAIL", "DJANGO_DEBUG is true in production"))
        if env.get("SECURE_SSL_REDIRECT", "").lower() == "false":
            rows.append(("WARN", "SECURE_SSL_REDIRECT is off in production"))
        for name in ("DJANGO_ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "CORS_ALLOWED_ORIGINS", "FRONTEND_URL"):
            if "localhost" in env.get(name, ""):
                rows.append(("WARN", f"{name} still names localhost"))
    return rows


def run(args, cwd):
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None


def health(url, env):
    headers, handlers = {}, []
    if urllib.parse.urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1"):
        # Straight to the container: no HTTP proxy, and the headers it expects.
        handlers.append(urllib.request.ProxyHandler({}))
        headers["X-Forwarded-Proto"] = "https"
        host = env.get("DJANGO_ALLOWED_HOSTS", "localhost").split(",")[0].strip().lstrip(".")
        headers["Host"] = host if host and host != "*" else "localhost"
    try:
        request = urllib.request.Request(url.rstrip("/") + "/health/", headers=headers)
        with urllib.request.build_opener(*handlers).open(request, timeout=10) as reply:
            return "OK", f"/health/ answered {reply.status}"
    except urllib.error.HTTPError as error:
        return "FAIL", f"/health/ answered {error.code}"
    except Exception as error:  # http.client errors are not OSError
        return "FAIL", f"/health/ unreachable ({type(error).__name__})"


def main(argv):
    if not argv or not os.path.isfile(os.path.join(argv[0], "docker-compose.yml")):
        raise SystemExit(__doc__)
    root = argv[0]
    url = "http://localhost:8000"
    if "--url" in argv:
        rest = argv[argv.index("--url") + 1:]
        if not rest or not rest[0].startswith(("http://", "https://")):
            raise SystemExit("--url needs an http:// or https:// address")
        url = rest[0]
    rows = [("OK" if shutil.which(t) else "FAIL", f"{t} {'found' if shutil.which(t) else 'missing'}")
            for t in ("docker", "openssl", "curl")]
    env_path = os.path.join(root, ".env")
    env = {}
    if os.path.isfile(env_path):
        env = read_env(env_path)
        rows += env_report(env)
        if os.name == "posix" and os.stat(env_path).st_mode & 0o077:
            rows.append(("WARN", ".env is readable by other users (chmod 600 .env)"))
    else:
        rows.append(("FAIL", "no .env (run ./scripts/init.sh)"))
    ps = run(["docker", "compose", "ps", "--status", "running", "--services"], root)
    if ps is None or ps.returncode:
        rows.append(("WARN", "could not list containers (is Docker running?)"))
    else:
        up = set(ps.stdout.split())
        rows += [("OK" if s in up else "FAIL", f"service {s} {'running' if s in up else 'not running'}")
                 for s in ("db", "redis", "backend", "worker", "beat")]
    rows.append(health(url, env))
    for level, message in rows:
        print(f"{level:5}{message}")
    return 1 if any(level == "FAIL" for level, _ in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
