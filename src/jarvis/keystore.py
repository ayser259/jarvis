"""Provider keys in the macOS login Keychain, via /usr/bin/security.

Items are generic passwords with service "jarvis.providers" and the provider name as
the account. Going through the `security` tool (rather than a Python binding) means
the Keychain's access list names one binary, so the daemon and any pantheon's Python
can read keys without a new "allow access" prompt for each interpreter.

Secrets never go on a command line: writes are fed to `security -i` on stdin.
"""
from __future__ import annotations

import os
import shlex
import subprocess

SERVICE = "jarvis.providers"
SECURITY = "/usr/bin/security"


class KeyMissing(LookupError):
    pass


def get(provider: str) -> str:
    # Env override, mainly for tests and for running off-Mac.
    env = os.environ.get(f"JARVIS_KEY_{provider.upper()}")
    if env:
        return env
    r = subprocess.run(
        [SECURITY, "find-generic-password", "-s", SERVICE, "-a", provider, "-w"],
        capture_output=True, text=True,
    )
    if r.returncode != 0 or not r.stdout.strip():
        raise KeyMissing(f"No {provider} key in the Keychain. Run: jarvis keys set {provider}")
    return r.stdout.strip()


def has(provider: str) -> bool:
    try:
        get(provider)
        return True
    except KeyMissing:
        return False


def set(provider: str, secret: str) -> None:  # noqa: A001 - mirrors the CLI verb
    secret = secret.strip()
    if not secret or "\n" in secret:
        raise ValueError("key must be one non-empty line")
    cmd = (
        f"add-generic-password -U -s {shlex.quote(SERVICE)} -a {shlex.quote(provider)} "
        f"-l {shlex.quote('Jarvis ' + provider + ' key')} -w {shlex.quote(secret)}\n"
    )
    r = subprocess.run([SECURITY, "-i"], input=cmd, capture_output=True, text=True)
    if r.returncode != 0 or "error" in r.stderr.lower():
        raise RuntimeError(f"Keychain write failed: {r.stderr.strip()}")


def delete(provider: str) -> bool:
    r = subprocess.run(
        [SECURITY, "delete-generic-password", "-s", SERVICE, "-a", provider],
        capture_output=True, text=True,
    )
    return r.returncode == 0
