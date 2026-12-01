"""Verify the experiment through two independent browsers and real HTTP requests."""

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
        contexts = [
            await browser.new_context(viewport={"width": 1000, "height": 900})
            for _ in range(2)
        ]
        a, b = [await context.new_page() for context in contexts]
        errors = []
        for label, page in zip(("A", "B"), (a, b)):
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(f"{args.url}/experiments.html?client={label}")
            await expect(page.locator("#connection")).to_contain_text("Connected")
        request = contexts[0].request

        async def snapshot():
            response = await request.get(args.url + "/api/experiments/state")
            assert response.ok
            return await response.json()

        async def reset(strategy, window=0):
            await expect(a.locator("#reset")).to_be_enabled()
            await a.locator("#strategy").select_option(strategy)
            if strategy == "coalesce":
                await a.locator("#window").select_option(str(window))
            async with a.expect_response(
                lambda response: response.url.endswith("/reset")
            ) as response:
                await a.locator("#reset").click()
            assert (await response.value).ok
            await expect(b.locator("#current")).to_contain_text(strategy)

        async def settle(count):
            for _ in range(160):
                state = await snapshot()
                if len(state["commands"]) >= count and not state["active"]:
                    for page in (a, b):
                        await expect(page.locator("#history tr")).to_have_count(
                            len(state["commands"])
                        )
                    return state
                await asyncio.sleep(0.05)
            raise AssertionError("Commands did not settle")

        variants = []
        for strategy, window in (
            ("baseline", 0),
            ("fresh", 0),
            ("desired", 0),
            ("coalesce", 100),
        ):
            await reset(strategy, window)
            await a.locator("#burst").select_option("2")
            await a.locator("#send-burst").click()
            state = await settle(2)
            assert (
                next(d for d in state["devices"] if d["id"] == "desk")["physical"]
                is False
            )
            assert state["metrics"]["applied_writes"] == (
                0 if strategy == "coalesce" else 2
            )
            if strategy == "coalesce":
                assert all(
                    command["status"] == "coalesced" for command in state["commands"]
                )
                assert len(state["batches"]) == 1
            else:
                assert (
                    state["commands"][1]["accepted_at"]
                    < state["commands"][0]["finished_at"]
                )
            variants.append(
                {"strategy": strategy, "window_ms": window, "metrics": state["metrics"]}
            )
            await a.locator("#keep").click()
            await expect(a.locator("#comparison-rows tr")).to_have_count(len(variants))

        for strategy, expected in (("fresh", False), ("desired", True)):
            await reset(strategy)
            await (
                a.locator('[data-device="desk"]')
                .get_by_role("button", name="External ON", exact=True)
                .click()
            )
            await a.get_by_role("button", name="TOGGLE", exact=True).click()
            state = await settle(1)
            assert (
                next(d for d in state["devices"] if d["id"] == "desk")["physical"]
                is expected
            )

        await reset("fresh")
        card = a.locator('[data-device="desk"]')
        await card.locator("summary").click()
        await a.get_by_label("desk Write delay", exact=True).fill("2000")
        async with a.expect_response(
            lambda response: response.request.method == "PATCH"
        ) as response:
            await a.get_by_label("desk Write delay", exact=True).press("Tab")
        assert (await response.value).ok
        await a.locator("#target").select_option("room:Bedroom")
        await a.get_by_role("button", name="ON", exact=True).click()
        await expect(a.locator('#history tr[data-status="running"]')).to_have_count(1)
        rejected = await request.post(
            args.url + "/api/experiments/reset",
            data={"strategy": "desired", "window_ms": 0},
        )
        assert rejected.status == 409
        await b.get_by_role("button", name="OFF", exact=True).click()
        await b.locator("#target").select_option("porch")
        await b.get_by_role("button", name="ON", exact=True).click()
        state = await settle(3)
        room, desk, porch = state["commands"]
        assert room["source"] == "Window A" and desk["source"] == "Window B"
        assert desk["accepted_at"] < room["finished_at"] <= desk["started_at"]
        assert porch["finished_at"] < room["finished_at"]
        assert {d["id"]: d["physical"] for d in state["devices"]} == {
            "desk": False,
            "bedside": True,
            "porch": True,
        }
        if args.screenshot:
            await a.screenshot(path=str(args.screenshot), full_page=True)
        assert not errors, errors
        report = {
            "two_independent_contexts": True,
            "variants": variants,
            "external_change_difference": True,
            "room_device_order": True,
            "independent_device_concurrency": True,
            "reset_while_busy_rejected": True,
            "javascript_errors": errors,
        }
        if args.output:
            args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8012")
    parser.add_argument("--browser")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--screenshot", type=Path)
    asyncio.run(main(parser.parse_args()))
