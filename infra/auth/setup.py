"""Create private configuration for the isolated local authorization stack."""

import ipaddress
import json
import subprocess
import hashlib
import os
from pathlib import Path
import secrets


def choose_subnet():
    try:
        identifiers = subprocess.check_output(
            ["docker", "network", "ls", "-q"], text=True, timeout=10
        ).split()
        networks = (
            json.loads(
                subprocess.check_output(
                    ["docker", "network", "inspect", *identifiers],
                    text=True,
                    timeout=10,
                )
            )
            if identifiers
            else []
        )
        used = [
            ipaddress.ip_network(item["Subnet"])
            for network in networks
            for item in ((network.get("IPAM") or {}).get("Config") or [])
            if item.get("Subnet")
        ]
    except (OSError, subprocess.SubprocessError, ValueError):
        used = []
    for candidate in ipaddress.ip_network("10.241.72.0/21").subnets(new_prefix=28):
        if not any(
            candidate.overlaps(subnet) for subnet in used if subnet.version == 4
        ):
            return str(candidate)
    raise SystemExit("No free subnet found; configure AUTH_SUBNET manually.")


def main():
    root = Path(__file__).resolve().parents[2]
    if not (root / ".env").exists():
        descriptor = os.open(root / ".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write((root / ".env.example").read_text())
    target = Path(__file__).with_name(".env")
    if target.exists():
        print("Existing infra/auth/.env preserved.")
        return
    bot_secret = secrets.token_urlsafe(32)
    worker_secret = secrets.token_urlsafe(32)
    content = (
        f"AUTH_POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n"
        f"INTEGRATION_BOT_API_TOKEN={bot_secret}\n"
        f"BOT_INTEGRATION_TOKEN={bot_secret}\n"
        f"INTEGRATION_WORKER_TOKEN={worker_secret}\n"
        f"BROWSER_CONTROL_TOKEN_SHA256={hashlib.sha256(worker_secret.encode()).hexdigest()}\n"
        f"AUTH_SUBNET={choose_subnet()}\n"
        "AUTH_BROWSER_PORT=8090\n"
        "AUTH_PUBLIC_ORIGIN=http://127.0.0.1:8090\n"
        "BROWSER_PROBES={}\n"
    )
    try:
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        print("Existing infra/auth/.env preserved.")
        return
    with os.fdopen(descriptor, "w") as stream:
        stream.write(content)
    print(
        "Created infra/auth/.env. Set BOT_TOKEN in the root .env before starting bot."
    )


if __name__ == "__main__":
    main()
