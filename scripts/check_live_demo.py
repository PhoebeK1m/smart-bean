"""Drive two live simulator clients and observe the shared dashboard devices."""

import argparse
import asyncio
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright, expect


async def main(args):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True, executable_path=args.browser
        )
        contexts = [
            await browser.new_context(viewport={"width": 760, "height": 1000})
            for _ in range(2)
        ]
        pages = [await context.new_page() for context in contexts]
        request = contexts[0].request
        metadata = await request.get(args.url + "/openapi.json")
        assert (await metadata.json())["info"][
            "title"
        ] == "Bean — offline concurrency demo", "Refusing to control a non-demo backend"
        errors = []
        for label, page in zip(("A", "B"), pages):
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(f"{args.url}/live.html?client={label}")
            await expect(page.locator("#connection")).to_contain_text("Connected")
        a, b = pages
        dashboard_context = await browser.new_context(
            viewport={"width": 800, "height": 480}
        )
        dashboard = await dashboard_context.new_page()
        dashboard.on("pageerror", lambda error: errors.append(str(error)))
        await dashboard.goto(args.url)
        await expect(dashboard.locator('[data-room="Bedroom"]')).to_be_attached()
        box = await dashboard.locator("#pages-viewport").bounding_box()
        await dashboard.mouse.move(650, box["y"] + 10)
        await dashboard.mouse.down()
        await dashboard.mouse.move(150, box["y"] + 10, steps=8)
        await dashboard.mouse.up()
        await dashboard.get_by_role(
            "button", name="Bedroom devices", exact=True
        ).click()

        async def reset():
            await expect(a.locator("#reset")).to_be_enabled()
            async with a.expect_response(
                lambda r: r.url.endswith("/api/demo/reset")
            ) as response:
                await a.locator("#reset").click()
            assert (await response.value).ok

        async def configure(page, id, *, delay=None, online=None):
            async with page.expect_response(
                lambda r: (
                    r.url.endswith(f"/api/demo/devices/{id}")
                    and r.request.method == "PATCH"
                )
            ) as response:
                if delay is not None:
                    await page.get_by_label(
                        f"{id.title()} delay", exact=True
                    ).select_option(str(delay))
                else:
                    await page.get_by_label(
                        f"{id.title()} online", exact=True
                    ).set_checked(online)
            assert (await response.value).ok

        async def click_command(page, selector, action):
            async with page.expect_response(
                lambda r: r.url.endswith("/api/commands") and r.request.method == "POST"
            ) as response:
                await (
                    page.locator(selector)
                    .get_by_role("button", name=action, exact=True)
                    .click()
                )
            result = await response.value
            assert result.status == 202
            return await result.json()

        async def completed(record, status="completed"):
            for page in pages:
                await expect(
                    page.locator(f'#history [data-command-id="{record["id"]}"]')
                ).to_have_attribute("data-status", status, timeout=15000)
            result = await request.get(f"{args.url}/api/commands/{record['id']}")
            return await result.json()

        async def states(expected):
            for page in pages:
                for id, value in expected.items():
                    await expect(
                        page.locator(f'[data-device="{id}"] .device-power')
                    ).to_have_text(value)
            for id in ("desk", "bedside"):
                if id in expected:
                    await expect(
                        dashboard.locator(
                            f'#room-detail-grid [data-id="{id}"] .device-status'
                        )
                    ).to_have_text(
                        {"ON": "● ON", "OFF": "○ OFF", "OFFLINE": "OFFLINE"}[
                            expected[id]
                        ],
                        timeout=2000,
                    )

        async def assistant_command(page, message):
            await page.locator("#message").fill(message)
            async with page.expect_response(
                lambda r: r.url.endswith("/api/assistant/v1/message")
            ) as response:
                await page.get_by_role("button", name="Send", exact=True).click()
            result = await response.value
            assert result.ok
            return await result.json()

        room_conflicts = []
        for other_action in ("off", "toggle"):
            await reset()
            await configure(a, "desk", delay=1000)
            await a.locator("#conflict-room").select_option("Bedroom")
            await a.locator("#conflict-action").select_option(other_action)
            await a.locator("#send-conflict").click()
            await expect(a.locator("#conflict-result")).to_have_attribute(
                "data-command-ids", re.compile(r'^\[".+",')
            )
            ids = json.loads(
                await a.locator("#conflict-result").get_attribute("data-command-ids")
            )
            pair = [await completed({"id": id}) for id in ids]
            pair.sort(key=lambda record: record["sequence"])
            assert pair[1]["accepted_at"] < pair[0]["finished_at"]
            assert pair[0]["finished_at"] <= pair[1]["started_at"]
            expected = "ON" if pair[1]["action"] == "on" else "OFF"
            await states({"desk": expected, "bedside": expected, "porch": "OFF"})
            await expect(a.locator("#conflict-result")).to_contain_text(
                f"Expected state after this pair: {expected}."
            )
            room_conflicts.append(pair)

        await reset()
        response = await assistant_command(a, "Turn on bedroom lights")
        assert response["status"] == "ok"
        await states({"desk": "ON", "bedside": "ON", "porch": "OFF"})

        await configure(a, "desk", delay=1000)
        desk = await click_command(a, '[data-device="desk"]', "ON")
        porch = await click_command(b, '[data-device="porch"]', "ON")
        porch = await completed(porch)
        desk = await completed(desk)
        assert desk["source"] == "Window A" and porch["source"] == "Window B"
        assert desk["started_at"] < porch["finished_at"] < desk["finished_at"]

        room = await click_command(a, '[data-room="Bedroom"]', "ON")
        individual = await click_command(b, '[data-device="desk"]', "OFF")
        room, individual = await asyncio.gather(completed(room), completed(individual))
        assert room["sequence"] < individual["sequence"]
        assert room["finished_at"] <= individual["started_at"]
        await states({"desk": "OFF", "bedside": "ON", "porch": "ON"})

        await reset()
        await configure(a, "desk", delay=1000)
        first = await click_command(a, '[data-room="Bedroom"]', "TOGGLE")
        second = await click_command(b, '[data-room="Bedroom"]', "TOGGLE")
        await asyncio.gather(completed(first), completed(second))
        await states({"desk": "OFF", "bedside": "OFF", "porch": "OFF"})

        await configure(b, "bedside", online=False)
        failure = await click_command(a, '[data-room="Bedroom"]', "ON")
        failure = await completed(failure, "failed")
        assert {
            result["device_id"]: result["status"] for result in failure["results"]
        } == {"bedside": "failed", "desk": "completed"}
        await states({"desk": "ON", "bedside": "OFFLINE", "porch": "OFF"})
        offline = await assistant_command(b, "Which devices are offline?")
        assert [device["id"] for device in offline["data"]["devices"]] == ["bedside"]

        await reset()
        await assistant_command(a, "Turn on all devices")
        response = await assistant_command(b, "Turn off everything except Porch")
        assert response["status"] == "ok"
        await states({"desk": "OFF", "bedside": "OFF", "porch": "ON"})
        before = (await (await request.get(args.url + "/api/demo/state")).json())[
            "commands"
        ]
        unsupported = await assistant_command(a, "Turn off everything except Missing")
        assert unsupported["status"] == "clarification"
        after = (await (await request.get(args.url + "/api/demo/state")).json())[
            "commands"
        ]
        assert [r["id"] for r in before] == [r["id"] for r in after]
        await states({"desk": "OFF", "bedside": "OFF", "porch": "ON"})
        assert not errors, errors
        if args.screenshot:
            await a.screenshot(path=str(args.screenshot), full_page=True)
        result = {
            "browser": browser.version,
            "independent_browser_contexts": 3,
            "dashboard_observes_shared_devices": True,
            "ordinary_workflow": True,
            "same_room_conflicts": room_conflicts,
            "independent_commands": {"desk": desk, "porch": porch},
            "conflicting_commands_ordered": True,
            "two_room_toggles_off": True,
            "partial_failure": failure,
            "offline_query": True,
            "exception_preserves_porch": True,
            "unknown_exception_writes_nothing": True,
            "javascript_errors": errors,
        }
        if args.output:
            args.output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8001")
    parser.add_argument("--browser", help="Path to installed Chrome/Chromium")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--screenshot", type=Path)
    asyncio.run(main(parser.parse_args()))
