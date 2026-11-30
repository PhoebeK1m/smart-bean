"""Discover with Tuya Local Bridge; save only encrypted keys and print Bean config.

Run from the project directory:
    uv run --extra discovery python scripts/discover_tuya.py --age AGE_RECIPIENT
No Home Assistant or Tuya developer credentials are needed. This command does
not add devices to Bean or send switch commands.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from app.devices.onboarding import CATALOG_PATH, save_catalog
from app.devices.tuya_broadcast import (
    BroadcastTarget,  # noqa: F401 - preserve the discovery helper interface
    active_broadcast_targets,  # noqa: F401
    scan_lan,
)

ROOT = Path(__file__).resolve().parents[1]
KEYS_FILE = ROOT / "secrets" / "tuya.env"


def sops(args: list[str], data: str | None = None) -> str:
    env = os.environ.copy()
    age_key = Path.home() / ".config" / "sops" / "age" / "keys.txt"
    if (
        not env.get("SOPS_AGE_KEY_FILE")
        and not env.get("SOPS_AGE_KEY")
        and age_key.is_file()
    ):
        env["SOPS_AGE_KEY_FILE"] = str(age_key)
    try:
        result = subprocess.run(
            ["sops", *args],
            input=data,
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
    except FileNotFoundError:
        raise RuntimeError(
            "Install SOPS and configure an age key before discovery."
        ) from None
    except subprocess.CalledProcessError:
        # Avoid printing stderr: upstream errors can include supplied plaintext.
        raise RuntimeError(
            "SOPS failed; check --age / .sops.yaml and your age decryption key."
        ) from None
    return result.stdout


def encrypt(keys: dict[str, str], recipient: str | None) -> str:
    args = [
        "encrypt",
        "--input-type",
        "json",
        "--output-type",
        "dotenv",
        "--filename-override",
        str(KEYS_FILE),
    ]
    if recipient:
        args.extend(["--age", recipient])
    return sops(args, json.dumps(keys))


def save_keys(ciphertext: str) -> None:
    KEYS_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=KEYS_FILE.parent, prefix=".tuya-", suffix=".env"
    )
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(ciphertext)
        os.replace(temp_name, KEYS_FILE)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def bean_entries(matches) -> tuple[list[dict], dict[str, str]]:
    entries = []
    keys = {}
    for match in matches:
        try:
            version = float(match.lan.version)
        except (TypeError, ValueError):
            version = None
        if version not in {3.1, 3.2, 3.3, 3.4, 3.5}:
            print(
                f"Skipping {match.id}: unsupported or unknown protocol version.",
                file=sys.stderr,
            )
            continue
        suffix = hashlib.sha256(match.id.encode()).hexdigest()[:16]
        key_env = f"BEAN_TUYA_KEY_{suffix.upper()}"
        keys[key_env] = match.cloud.local_key
        entries.append(
            {
                "id": f"tuya-{suffix}",
                "name": match.cloud.name or match.id,
                "type": "tuya",
                "capabilities": ["switch"],
                "dev_id": match.id,
                "address": match.lan.ip,
                "local_key_env": key_env,
                "version": version,
                "switch_dps": 1,
            }
        )
    return entries, keys


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--age",
        help="SOPS age public recipient (or use .sops.yaml / SOPS_AGE_RECIPIENTS)",
    )
    parser.add_argument(
        "--seconds", type=int, default=18, help="LAN scan duration, 1–60 seconds"
    )
    args = parser.parse_args()
    if not 1 <= args.seconds <= 60:
        parser.error("--seconds must be between 1 and 60")

    try:
        import qrcode
        from tuya_local_bridge.cloud import TuyaCloudSession, login_interactive
        from tuya_local_bridge.discovery import scan
        from tuya_local_bridge.match import reconcile
    except ImportError:
        parser.exit(1, "Install discovery dependencies: uv sync --extra discovery\n")

    # Validate encryption/decryption before asking the user to log in.
    old_keys = (
        json.loads(sops(["decrypt", "--output-type", "json", str(KEYS_FILE)]))
        if KEYS_FILE.exists()
        else {}
    )
    if not isinstance(old_keys, dict) or not all(
        isinstance(v, str) for v in old_keys.values()
    ):
        raise RuntimeError(
            "Expected a SOPS-encrypted environment file at secrets/tuya.env."
        )
    encrypt(old_keys, args.age)

    def show_qr(challenge):
        print(
            "Scan this QR with the Smart Life app and approve the login.",
            file=sys.stderr,
        )
        qr = qrcode.QRCode(border=2)
        qr.add_data(challenge.payload)
        qr.make(fit=True)
        qr.print_ascii(out=sys.stderr, invert=True)

    user_code = input(
        "Smart Life → Me → Settings → Account and Security → User Code: "
    ).strip()
    if not user_code:
        parser.error("User Code is required")
    token = login_interactive(user_code, show_qr)
    # No path: the bridge keeps login tokens in memory and does not save them.
    session = TuyaCloudSession(token)
    cloud = session.devices()
    print(f"Listening on the LAN for {args.seconds}s…", file=sys.stderr)
    result = reconcile(cloud, scan_lan(scan, args.seconds))
    print(
        f"Matched: {len(result.matched)}; cloud-only: {len(result.cloud_only)}; "
        f"LAN-only: {len(result.lan_only)}",
        file=sys.stderr,
    )
    entries, keys = bean_entries(result.matched)
    if not entries:
        print(
            "No usable matches. Check the Smart Life account and local network; no files changed."
        )
        return
    save_keys(encrypt({**old_keys, **keys}, args.age))
    save_catalog(entries, CATALOG_PATH)
    print(
        "Keys saved encrypted in secrets/tuya.env. Existing keys were preserved.",
        file=sys.stderr,
    )
    print(
        "Restart Bean with with-secrets secrets/tuya.env -- uv run uvicorn app.main:app. "
        "Then open BEAN → DEVICES → + ADD DEVICE and choose a discovered device. "
        "A private local catalog was saved; keys are never included in it.",
        file=sys.stderr,
    )
    print(
        "Discovery does not identify the power datapoint; verify switch_dps for your model.",
        file=sys.stderr,
    )
    print(json.dumps(entries, indent=2))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Discovery cancelled.")
    except Exception as exc:  # noqa: BLE001 - redact upstream errors at the CLI boundary
        # Do not dump a traceback containing authentication tokens or local keys.
        message = (
            str(exc)
            if type(exc) is RuntimeError
            else f"Discovery failed ({type(exc).__name__}); retry login/network discovery."
        )
        sys.exit(message)
