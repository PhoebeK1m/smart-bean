"""Exercise only the isolated demo through two real browser pages."""

import argparse
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright, expect


async def main(args):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True, executable_path=args.browser
        )
        context = await browser.new_context(viewport={"width": 800, "height": 480})
        metadata = await context.request.get(args.url + "/openapi.json")
        assert (await metadata.json())["info"][
            "title"
        ] == "Bean — offline concurrency demo", "Refusing to control a non-demo backend"
        for room in ("Bedroom", "Outside"):
            assert (await context.request.post(f"{args.url}/api/rooms/{room}/off")).ok
        pages = [await context.new_page(), await context.new_page()]
        errors = []
        for page in pages:
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(args.url, wait_until="networkidle")
            box = await page.locator("#pages-viewport").bounding_box()
            y = box["y"] + 10
            await page.mouse.move(650, y)
            await page.mouse.down()
            await page.mouse.move(150, y, steps=8)
            await page.mouse.up()
        await asyncio.gather(
            pages[0].locator('[data-room="Bedroom"]').click(),
            pages[1].locator('[data-room="Outside"]').click(),
        )
        for page in pages:
            await expect(page.locator('[data-room="Bedroom"]')).to_have_class(
                "device-card room on", timeout=10000
            )
            await expect(page.locator('[data-room="Outside"]')).to_have_class(
                "device-card room on", timeout=10000
            )

        async def submit(page, payload):
            response = await page.request.post(args.url + "/api/commands", data=payload)
            assert response.status == 202
            return await response.json()

        async def completed(record):
            async with asyncio.timeout(5):
                while True:
                    response = await context.request.get(
                        f"{args.url}/api/commands/{record['id']}"
                    )
                    current = await response.json()
                    if current["status"] not in ("queued", "running"):
                        assert current["status"] == "completed", current
                        return current
                    await asyncio.sleep(0.02)

        first = await submit(pages[0], {"device_ids": ["desk"], "action": "on"})
        second = await submit(pages[1], {"device_ids": ["desk"], "action": "off"})
        assert first["sequence"] < second["sequence"]
        await asyncio.gather(completed(first), completed(second))
        assert not (
            await (await context.request.get(args.url + "/api/devices/desk")).json()
        )["on"]
        await context.request.post(args.url + "/api/rooms/Bedroom/off")
        pair = await asyncio.gather(
            *(submit(page, {"room": "Bedroom", "action": "toggle"}) for page in pages)
        )
        await asyncio.gather(*(completed(record) for record in pair))
        states = await (await context.request.get(args.url + "/api/devices")).json()
        assert all(not state["on"] for state in states if state["room"] == "Bedroom")
        for page in pages:
            await expect(page.locator('[data-room="Bedroom"]')).to_have_class(
                "device-card room", timeout=10000
            )
        assert not errors, errors
        if args.screenshot:
            await pages[0].screenshot(path=str(args.screenshot))
        report = {
            "browser": browser.version,
            "two_windows": True,
            "independent_controls": True,
            "conflicting_commands": True,
            "room_toggle_pair": True,
            "javascript_errors": errors,
        }
        if args.output:
            args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8001")
    parser.add_argument(
        "--browser", help="Optional installed Chromium/Chrome executable"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--screenshot", type=Path)
    asyncio.run(main(parser.parse_args()))
