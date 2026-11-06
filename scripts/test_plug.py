"""Read status, switch OFF, wait two seconds, then switch ON (leaves plug ON).

Run from the project directory, preferably with Bean stopped:
    with-secrets secrets/tuya.env -- uv run python scripts/test_plug.py
Use --status-only to read without switching, or --device ID to select a plug.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import tinytuya
from tinytuya.core.error_helper import error_codes

CONFIG = Path(__file__).resolve().parents[1] / "config" / "devices.json"


def checked(payload, operation: str) -> dict:
    if not isinstance(payload, dict):
        raise RuntimeError(f"{operation}: no valid response from the plug")
    if "Error" in payload:
        # Print library-defined errors only; raw payloads may contain secrets.
        try:
            code = int(payload.get("Err"))
        except (TypeError, ValueError):
            code = None
        message = error_codes.get(code, "Unknown device error")
        raise RuntimeError(f"{operation}: {message} (code {code})")
    return payload


def read_state(device, switch: int) -> bool:
    payload = checked(device.status(), "Read status")
    dps = payload.get("dps")
    state = dps.get(str(switch)) if isinstance(dps, dict) else None
    if not isinstance(state, bool):
        raise RuntimeError(f"Status has no boolean power datapoint {switch}")
    print(f"Confirmed {'ON' if state else 'OFF'} (DPS {switch})", flush=True)
    return state


def set_state(device, switch: int, on: bool) -> None:
    print(f"Sending {'ON' if on else 'OFF'}...", flush=True)
    checked(device.set_status(on, switch), "Switch command")
    if read_state(device, switch) is not on:
        raise RuntimeError("Plug's reported state does not match the command")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", help="Device ID from config/devices.json")
    parser.add_argument("--status-only", action="store_true")
    args = parser.parse_args(argv)
    device = None
    try:
        entries = json.loads(CONFIG.read_text())
        matches = [
            entry
            for entry in entries
            if entry.get("type") == "tuya"
            and not entry.get("disabled")
            and (args.device is None or entry.get("id") == args.device)
        ]
        if len(matches) != 1:
            raise RuntimeError("Select exactly one enabled Tuya plug with --device ID")
        entry = matches[0]
        key_env = entry["local_key_env"]
        key = os.environ.get(key_env)
        if not key:
            raise RuntimeError(
                f"Missing {key_env}; run with with-secrets secrets/tuya.env -- ..."
            )
        print(
            f"Connecting to {entry['id']} at {entry['address']} "
            f"(protocol {entry.get('version', 3.3)})...",
            flush=True,
        )
        device = tinytuya.OutletDevice(
            entry["dev_id"],
            entry["address"],
            key,
            version=entry.get("version", 3.3),
        )
        device.set_socketTimeout(3)
        device.set_socketRetryLimit(1)
        device.set_socketPersistent(True)
        switch = entry.get("switch_dps", 1)
        read_state(device, switch)
        if not args.status_only:
            try:
                set_state(device, switch, False)
                print("Waiting 2 seconds...", flush=True)
                time.sleep(2)
            finally:
                # Attempt ON even if the OFF readback or pause fails/is interrupted.
                set_state(device, switch, True)
            print("OFF/ON test passed; plug is ON.", flush=True)
        return 0
    except RuntimeError as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        # Do not expose exception payloads or keys.
        print(f"Failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        if device is not None:
            device.close()


if __name__ == "__main__":
    sys.exit(main())
