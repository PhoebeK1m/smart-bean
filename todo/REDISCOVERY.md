# BEAN Feature Specification: Automatic Tuya IP Rediscovery

**Status:** Proposed / Backlog  
**Priority:** Medium  
**Feature:** Automatic local IP resolution and recovery for Tuya devices  
**Component:** `TuyaDeviceResolver`  
**Dependencies:** TinyTuya 1.20.0, existing BEAN Tuya integration

---

## 1. Overview

BEAN should automatically recover connectivity to previously paired Tuya devices when their local IP addresses change.

Currently, BEAN stores a device's IP address during initial discovery. If the router subsequently assigns a different IP through DHCP, BEAN may continue attempting to connect to the outdated address, causing device-control operations to fail.

The proposed solution introduces a `TuyaDeviceResolver` responsible for identifying previously paired devices on the LAN, resolving their current IP addresses, and updating BEAN's stored device configuration.

**Primary goal:** Users should only need to pair a Tuya device once. Subsequent IP address changes should be handled automatically whenever local discovery is possible.

This feature must operate locally and should not require repeated Smart Life authentication.

## 2. Problem Statement

### Current behavior

1. User discovers a Tuya device.
2. BEAN saves its device ID, local key reference, protocol version, and IP address.
3. The device's DHCP-assigned IP changes.
4. BEAN attempts to connect using the outdated IP.
5. Local control fails with a network error.
6. User must manually rediscover the device or update its IP.

Example:

```text
Original IP: 192.168.0.187
New IP:      192.168.0.204

BEAN → 192.168.0.187 → Connection failed
```

### Desired behavior

```text
BEAN → Connection failed
     → Discover Tuya devices on LAN
     → Match existing Tuya device ID
     → Verify new IP
     → Update stored address
     → Retry original operation
     → Success
```

The process should be automatic, bounded, secure, and transparent to the user.

## 3. Scope

### In scope

- Automatic local IP rediscovery after connection failures.
- Matching discovered devices against previously paired Tuya device IDs.
- Reusing existing encrypted local keys.
- Verifying discovered addresses before accepting them.
- Updating cached and persisted device addresses.
- Retrying the original operation after successful recovery.
- Supporting multiple Tuya devices.
- Supporting devices using Tuya protocol v3.5.
- Handling macOS local-network permissions and discovery failures gracefully.
- Providing useful diagnostic logs.

### Out of scope

- Initial Smart Life account authentication.
- Initial device pairing or cloud-to-LAN matching.
- Automatically retrieving or rotating local keys.
- Changing device protocol versions.
- Discovering unrelated or unpaired devices for automatic enrollment.
- Changing router DHCP settings.
- Modifying TinyTuya's installed package.
- Cloud-based device control as a fallback.
- Continuous background network scanning.

## 4. Proposed Architecture

Introduce a device-resolution component separate from the existing Tuya control implementation.

Suggested structure (adapt to existing project conventions):

```text
smart-bean/
├── scripts/
│   └── discover_tuya.py
└── <existing application package>/
    └── devices/
        └── tuya/
            ├── resolver.py
            ├── discovery.py
            ├── client.py
            └── models.py
```

These are conceptual modules, not required file paths.

### 4.1 TuyaDeviceResolver

Responsibilities:

- Resolve a paired device ID to its current LAN address.
- Check cached and persisted addresses.
- Trigger discovery when appropriate.
- Validate discovered device identity.
- Verify connectivity.
- Persist verified address changes.
- Coordinate retries and recovery cooldowns.

Proposed interface:

```python
class TuyaDeviceResolver:
    async def resolve(
        self,
        device_id: str,
        *,
        force_refresh: bool = False,
    ) -> str:
        """Return a verified local IP or raise a resolution error."""

    async def invalidate(self, device_id: str) -> None:
        """Mark the cached address as potentially stale."""

    async def rediscover(self, device_id: str) -> str:
        """Find and verify a paired device on the LAN."""
```

The implementation may use synchronous TinyTuya APIs through an appropriate executor if BEAN's device layer is asynchronous.

### 4.2 TuyaLanDiscovery

Responsibilities:

- Listen for Tuya UDP discovery announcements.
- Send active discovery requests when supported.
- Enumerate valid local IPv4 interfaces.
- Calculate subnet-specific broadcast addresses.
- Return discovered device identities and addresses.
- Handle duplicate or malformed responses.

Reuse the existing discovery integration wherever possible.

### 4.3 TuyaDeviceClient

Responsibilities:

- Execute device-control commands.
- Report network-level connection failures.
- Request address recovery when appropriate.
- Retry an operation only when safe.

The resolver should not contain switch-control or datapoint-specific logic.

## 5. Device Identity and Configuration

The Tuya device ID (`dev_id`) is the stable logical identifier.

The IP address is a mutable network location, not a device identity.

Example configuration:

```json
{
  "id": "tuya-smart-plug",
  "name": "Smart Plug",
  "type": "tuya",
  "dev_id": "<existing-device-id>",
  "address": "192.168.0.187",
  "local_key_env": "<existing-key-reference>",
  "version": 3.5,
  "switch_dps": 1
}
```

Do not change the existing configuration schema unless necessary.

The resolver should continue using BEAN's established device configuration and secret-management mechanisms.

**Never store decrypted local keys in resolver logs, caches, or new plaintext configuration files.**

## 6. Resolution and Recovery Algorithm

### 6.1 Normal connection

1. Retrieve the device's current cached or persisted IP.
2. Attempt the requested device operation.
3. If the operation succeeds, continue normally.
4. Do not perform unnecessary discovery.

### 6.2 Connection failure

On an eligible connection failure:

1. Classify the error.
2. Invalidate the potentially stale address.
3. Check whether another recovery attempt is already running for the same device.
4. Start a bounded LAN discovery scan.
5. Search discovered results for the exact `dev_id`.
6. Reject results without a trustworthy identity match.
7. If a candidate is found, attempt an authenticated local connection using the existing local key and protocol version.
8. Update the cached and persisted address only after successful verification.
9. Retry the original operation if retrying is safe.
10. Return the result or a structured recovery error.

### 6.3 Retry eligibility

Automatically trigger rediscovery for errors suggesting the device is unreachable, including:

- Connection timeout.
- Connection refused.
- No route to host.
- Network unreachable.
- TCP connection establishment failure.

Do not automatically trigger IP rediscovery for:

- Invalid local key.
- Authentication or decryption failure.
- Unsupported protocol version.
- Invalid datapoint.
- Device command rejected.
- Application-level validation failure.

Unknown errors should not automatically trigger repeated scans.

## 7. Discovery Strategy

### 7.1 Passive discovery

Listen for supported Tuya LAN announcements, including relevant UDP discovery ports such as `6666` and `6667`.

Capture the advertised device ID, IP address, and protocol information when available.

### 7.2 Active discovery

Use TinyTuya's supported discovery mechanism to send discovery requests.

For protocol v3.5 devices, account for UDP port `7000`.

### 7.3 Broadcast address selection

The implementation must not rely exclusively on `255.255.255.255`.

A previous macOS environment exhibited the following behavior:

```text
Mac IP:              192.168.0.61
Subnet broadcast:    192.168.0.255

TinyTuya automatic:
255.255.255.255 → discovery failure

Explicit subnet broadcast:
192.168.0.255 → successful discovery
```

Requirements:

- Enumerate active IPv4 interfaces.
- Prefer interfaces capable of local broadcast.
- Derive broadcast addresses from actual interface addresses and subnet masks.
- Exclude loopback and inappropriate tunnel interfaces.
- Support multiple eligible LAN interfaces.
- Handle missing broadcast information gracefully.
- Avoid hardcoding interface names, local IPs, or subnet addresses.
- Preserve compatibility with TinyTuya 1.20.0.

Reuse the permanent broadcast-selection fix from the existing discovery implementation if available.

### 7.4 Discovery limitations

Some Tuya devices may not respond to active discovery or emit observable broadcasts.

The resolver must not assume discovery will always succeed.

If the device cannot be identified, preserve the existing configuration and report a recoverable error.

## 8. Address Verification and Security

A newly discovered IP must not be trusted solely because it is reachable.

Verification requirements:

1. Match the discovered identity against the exact paired `dev_id`.
2. Use the existing local key reference and configured protocol version.
3. Establish an authenticated local session or perform a safe status read.
4. Accept the new address only after verification succeeds.

Do not use ping success as proof of device identity.

Do not update a device's IP based only on MAC address, hostname, response timing, or discovery order.

If multiple candidates claim the same device ID, do not select one arbitrarily. Verify candidates and fail safely if ambiguity remains.

Do not log device keys, authentication payloads, or decrypted protocol messages.

## 9. Caching and Persistence

### Runtime cache

Maintain an in-memory mapping of device IDs to last verified addresses.

Example:

```python
{
    "<device-id>": {
        "address": "192.168.0.204",
        "last_verified": "<timestamp>",
    }
}
```

This is conceptual; use existing project data structures where possible.

### Persistence

When rediscovery verifies a changed IP:

- Update the device's existing stored address.
- Preserve all other configuration fields.
- Write changes atomically where supported.
- Avoid unnecessary writes when the address is unchanged.
- Keep existing encrypted key storage untouched.

The runtime cache should be invalidated when the user manually changes a device's address or removes the device.

## 10. Timeouts, Retries, and Concurrency

Recommended initial defaults, configurable and subject to testing:

| Setting | Default |
|---|---|
| Discovery timeout | 10 seconds |
| Recovery attempts | 1 per failed operation |
| Retry after successful resolution | 1 |
| Recovery cooldown | 30 seconds |
| Concurrent scans per device | 1 |

A failed operation must not cause an infinite discovery loop.

If multiple requests fail for the same device simultaneously, they should share one recovery operation rather than start duplicate scans.

Where practical, concurrent recovery for different devices should share discovery results to avoid unnecessary network traffic.

If BEAN receives a shutdown or cancellation request, recovery must terminate cleanly.

## 11. Safe Command Retry

Rediscovery and command retry are separate concerns.

For read-only operations such as status checks, one retry is generally appropriate after address verification.

For state-changing operations, BEAN must account for ambiguous failures. A connection may drop after the device has executed a command but before BEAN receives confirmation.

Requirements:

- Never retry state-changing commands indefinitely.
- Prefer state-setting commands over non-idempotent toggles.
- Where possible, read the device's state after reconnecting before deciding whether a retry is needed.
- Avoid automatically replaying operations that could cause unintended repeated actions.

For example, `set_power(True)` is generally safer to retry than `toggle_power()`.

## 12. macOS Local Network Permissions

macOS may restrict local-network access for applications that launch BEAN.

This was observed when VS Code lacked permission to access local devices, preventing connectivity even though Terminal network tests worked.

Requirements:

- Distinguish suspected local-network permission failures from ordinary device unavailability where possible.
- Avoid repeatedly scanning when permissions appear blocked.
- Display actionable guidance.

Example:

```text
Unable to reach Tuya device on the local network.

Check:
System Settings → Privacy & Security → Local Network

Ensure the application running BEAN (such as VS Code
or Terminal) has local-network access.
```

The application must not attempt to bypass macOS permission controls.

## 13. Logging and Observability

Provide structured diagnostic events for:

- Connection failure.
- Rediscovery started.
- Selected network interfaces.
- Selected broadcast addresses.
- Candidate devices discovered.
- Device ID matched.
- Candidate verification succeeded or failed.
- Device address updated.
- Original operation retried.
- Recovery failed or timed out.

Example:

```text
[tuya] Connection failed for Smart Plug
[tuya] Starting LAN rediscovery
[tuya] Using broadcast 192.168.0.255 via en0
[tuya] Matched configured device ID
[tuya] Verified new address 192.168.0.204
[tuya] Updated saved device address
[tuya] Retrying status request
[tuya] Connection restored
```

Logs must exclude local keys, account credentials, and decrypted device payloads.

## 14. User Experience

### Successful recovery

Recovery should generally happen automatically without user interaction.

Optional nonintrusive status:

```text
Smart Plug reconnected.
Its local network address was updated automatically.
```

### Failed recovery

Provide a concise actionable error:

```text
Unable to reconnect to Smart Plug.

BEAN attempted local rediscovery but could not
verify the device.

Check that the plug is powered on, connected to
Wi-Fi, and that BEAN has Local Network permission.
```

Do not request Smart Life reauthentication for routine local IP changes.

## 15. Testing Requirements

### Unit tests

- Existing cached address works.
- Connection failure triggers rediscovery.
- Correct device ID matches a discovered address.
- Incorrect device ID is rejected.
- Unverified candidate is rejected.
- Verified address is cached and persisted.
- Unchanged address does not cause unnecessary writes.
- No discovery result preserves existing configuration.
- Timeout returns a structured error.
- Authentication errors do not trigger IP rediscovery.
- Cooldown prevents repeated scans.
- Concurrent requests share recovery work.
- Unsafe operations are not blindly retried.

### Network tests

- Subnet broadcast selection works on macOS.
- Multiple network interfaces are handled.
- VPN/tunnel interfaces do not override valid LAN discovery.
- Discovery handles missing broadcast metadata.
- TinyTuya 1.20.0 compatibility is maintained.
- UDP discovery failure does not crash BEAN.

### Integration tests

Use a real Tuya v3.5 smart plug to verify:

1. Pair and configure the device.
2. Confirm normal local control.
3. Change its DHCP-assigned IP or simulate a stale saved address.
4. Execute a status request.
5. Confirm rediscovery identifies the existing device.
6. Confirm the new address is verified and persisted.
7. Confirm local control works again.
8. Restart BEAN and verify it uses the updated address.
9. Verify that no Smart Life reauthentication is required.

## 16. Acceptance Criteria

The feature is complete when:

- [ ] BEAN detects eligible local connection failures.
- [ ] BEAN automatically performs bounded LAN rediscovery.
- [ ] Discovery uses appropriate subnet broadcast addresses.
- [ ] Devices are matched using their existing Tuya device IDs.
- [ ] Candidate addresses are authenticated before being saved.
- [ ] Verified IP changes update existing device configuration.
- [ ] Safe operations are retried automatically.
- [ ] Existing encrypted local keys are preserved.
- [ ] No Smart Life login is required for ordinary IP recovery.
- [ ] Failed rediscovery produces a clear actionable error.
- [ ] Multiple devices and concurrent requests are handled safely.
- [ ] Unit and integration tests pass.
- [ ] Existing Tuya control behavior remains backward compatible.

## 17. Suggested Implementation Phases

### Phase 1 — Core resolver

Implement device ID-based resolution, discovery, address verification, and in-memory caching.

### Phase 2 — Connection recovery

Integrate the resolver with BEAN's Tuya client. Add eligible-error classification, bounded retries, and concurrency protection.

### Phase 3 — Persistence and diagnostics

Persist verified IP changes, add structured logs, and provide user-facing recovery messages.

### Phase 4 — Hardening

Add multi-interface handling, permission diagnostics, comprehensive tests, and recovery edge-case coverage.

---

## 18. Future Enhancements

Potential follow-up features, not required for the initial implementation:

- Proactive rediscovery when BEAN starts.
- Periodic low-frequency device health checks.
- Shared discovery across multiple Tuya devices.
- Optional DHCP reservation guidance in the device settings UI.
- Manual **Rediscover IP** action.
- Device connection health and last-seen information.
- Event-driven updates when a device announces a new address.

## 19. Implementation Guidance for Coding Agent

When implementing this feature:

1. Inspect BEAN's existing Tuya discovery, device-control, configuration, and secret-storage implementations.
2. Reuse existing abstractions and avoid introducing duplicate discovery logic.
3. Keep the resolver independent of device-specific datapoints.
4. Do not modify installed TinyTuya package files.
5. Prefer a minimal, testable integration over a broad refactor.
6. Preserve backward compatibility with existing configured devices.
7. Document any deviations from this specification.

**Definition of done:** A previously paired Tuya device remains controllable through BEAN after its DHCP-assigned IP changes, provided local discovery and authenticated communication remain available, without requiring the user to manually rediscover or re-pair it.
