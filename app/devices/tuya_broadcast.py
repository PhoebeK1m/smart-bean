"""Shared subnet broadcast selection for pairing and runtime rediscovery."""

import ipaddress
import socket
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

TESTED_TINYTUYA_VERSION = "1.20.0"

ScanResult = TypeVar("ScanResult")


@dataclass(frozen=True)
class BroadcastTarget:
    interface: str
    source_ip: str
    broadcast: str


def active_broadcast_targets() -> tuple[BroadcastTarget, ...]:
    """Return subnet broadcasts for active, non-point-to-point IPv4 links."""
    try:
        import psutil

        addresses_by_interface = psutil.net_if_addrs()
        stats_by_interface = psutil.net_if_stats()
    except (ImportError, OSError, RuntimeError) as exc:
        print(
            f"Could not inspect LAN interfaces ({type(exc).__name__}); "
            "using TinyTuya automatic broadcast detection.",
            file=sys.stderr,
        )
        return ()

    targets: set[BroadcastTarget] = set()
    for interface, addresses in addresses_by_interface.items():
        stats = stats_by_interface.get(interface)
        if stats is not None and not stats.isup:
            continue
        flags = getattr(stats, "flags", "")
        if flags and (
            "pointopoint" in flags or "loopback" in flags or "broadcast" not in flags
        ):
            continue
        for address in addresses:
            if address.family != socket.AF_INET or address.ptp or not address.netmask:
                continue
            try:
                source = ipaddress.IPv4Address(address.address)
                network = ipaddress.IPv4Interface(f"{source}/{address.netmask}").network
            except (ipaddress.AddressValueError, ipaddress.NetmaskValueError):
                continue
            if (
                source.is_loopback
                or source.is_link_local
                or source.is_multicast
                or source.is_unspecified
                or network.prefixlen >= 31
            ):
                continue
            targets.add(
                BroadcastTarget(
                    interface=interface,
                    source_ip=str(source),
                    broadcast=str(network.broadcast_address),
                )
            )
    return tuple(
        sorted(targets, key=lambda target: (target.interface, target.source_ip))
    )


def scan_lan(scan: Callable[[int], ScanResult], seconds: int) -> ScanResult:
    """Run bridge discovery with subnet broadcasts selected by this project.

    TinyTuya 1.20 does not install either of its optional interface-enumeration
    libraries, so it otherwise falls back to 255.255.255.255. The bridge does
    not expose TinyTuya's interface list, which makes this narrowly scoped
    override necessary. The original function is always restored after scan.
    """
    targets = active_broadcast_targets()
    if not targets:
        print(
            "No active broadcast-capable IPv4 interface found; "
            "using TinyTuya automatic broadcast detection.",
            file=sys.stderr,
        )
        return scan(seconds)

    import tinytuya
    from tinytuya import scanner

    for target in targets:
        print(
            f"LAN discovery interface {target.interface}: source "
            f"{target.source_ip}, broadcast {target.broadcast}",
            file=sys.stderr,
        )
    if tinytuya.__version__ != TESTED_TINYTUYA_VERSION:
        print(
            f"TinyTuya {tinytuya.__version__} is installed; the broadcast adapter "
            f"was tested with {TESTED_TINYTUYA_VERSION}.",
            file=sys.stderr,
        )

    original = getattr(scanner, "get_ip_to_broadcast", None)
    if not callable(original):
        print(
            "This TinyTuya version has no compatible broadcast hook; "
            "using its automatic broadcast detection.",
            file=sys.stderr,
        )
        return scan(seconds)

    broadcasts = {target.broadcast: target.source_ip for target in targets}
    scanner.get_ip_to_broadcast = lambda: broadcasts.copy()
    try:
        return scan(seconds)
    finally:
        scanner.get_ip_to_broadcast = original
