"""Build the six-slide writeup from recorded evidence (requires reportlab)."""

import argparse
import json
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 960, 540
INK = HexColor("#302a25")
MUTED = HexColor("#6e6257")
PAPER = HexColor("#f8f4ed")
ACCENT = HexColor("#53664a")
RULE = HexColor("#d8cbbb")


def build(output: Path):
    results = json.loads((ROOT / "evaluation/results/concurrency.json").read_text())
    commit = results["commit"]
    serial = results["benchmark"]["serial_median_ms"]
    concurrent = results["benchmark"]["concurrent_median_ms"]
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas = Canvas(str(output), pagesize=(WIDTH, HEIGHT), invariant=1)
    canvas.setTitle("Bean: Concurrent Commands and Consistent Shared Device State")
    canvas.setAuthor("Phoebe Kim; implementation and evidence assistance by Codex")
    canvas.setSubject("Six-slide university final project writeup, 2026-11-30")

    def paragraph(text, x, top, width=864, size=19, color=INK, bold=False):
        style = ParagraphStyle(
            "slide",
            fontName="Helvetica-Bold" if bold else "Helvetica",
            fontSize=size,
            leading=size * 1.32,
            textColor=color,
        )
        item = Paragraph(text, style)
        _, height = item.wrap(width, HEIGHT)
        assert top - height >= 44, f"Slide content overflows: {text[:50]}"
        item.drawOn(canvas, x, top - height)
        return top - height

    def start(number, label, title):
        canvas.setFillColor(PAPER)
        canvas.rect(0, 0, WIDTH, HEIGHT, fill=1, stroke=0)
        paragraph(label.upper(), 48, 508, size=12, color=ACCENT, bold=True)
        paragraph(title, 48, 478, size=33, bold=True)
        canvas.setStrokeColor(RULE)
        canvas.line(48, 37, 912, 37)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 10)
        canvas.drawString(48, 20, f"BEAN  /  evidence 2026-11-30  /  {commit[:7]}")
        canvas.drawRightString(912, 20, f"{number} / 6")

    def item(title, body, x, top, width=408):
        bottom = paragraph(title, x, top, width, size=20, bold=True)
        return paragraph(body, x, bottom - 10, width, size=17, color=MUTED) - 22

    start(1, "What I built", "Bean")
    paragraph(
        "A Concurrent Smart Home Assistant<br/>with Consistent Shared Device State",
        48,
        418,
        size=30,
        bold=True,
    )
    paragraph(
        "My existing touchscreen and voice assistant became the basis for a focused "
        "concurrency project: ordered commands, protected state, and independent "
        "correctness checks.",
        48,
        316,
        width=830,
        size=21,
    )
    paragraph(
        "Scope change: Interactive GPU Particle Physics Sandbox → Bean, "
        "for a personally useful application with measurable software logic.",
        48,
        215,
        size=17,
        color=MUTED,
    )
    paragraph(
        "Demo: two dashboard windows, conflicting commands, the original race, "
        "reference agreement, and measured parallelism. No hardware or external APIs.",
        48,
        151,
        size=17,
    )
    paragraph(
        'Repository: <link href="https://github.com/PhoebeK1m/smart-bean" color="#53664a">'
        "github.com/PhoebeK1m/smart-bean</link><br/>"
        f"Final evaluated implementation: {escape(commit)} (local; not pushed)",
        48,
        91,
        size=12,
        color=MUTED,
    )
    canvas.showPage()

    start(2, "My contribution", "An existing assistant; two new core components")
    y = item(
        "Starting point · 875bc98",
        "Dashboard, calendar/weather, deterministic command parsing, voice workers, "
        "TinyTuya control, per-device locks, and independent-device overlap.",
        48,
        411,
    )
    item(
        "Technology retained",
        "Python 3.12.4 / asyncio; FastAPI 0.162.0; Uvicorn 0.54.0; "
        "TinyTuya 1.20.0; plain HTML/CSS/JS. pytest 9.2.0 and "
        "pytest-asyncio 1.4.1.post1. Library links and optional voice versions: README.",
        48,
        y,
    )
    y = item(
        "A · Consistent shared state",
        "Protected read-modify-write and confirmation; safe poll publication; "
        "room decisions, device replacement checks, and browser revisions.",
        504,
        411,
    )
    item(
        "B · Central command scheduling",
        "Acceptance IDs/order, overlapping groups, parallel disjoint targets, "
        "bounded capacity, status, partial outcomes, timeout and cancellation cleanup.",
        504,
        y,
    )
    paragraph(
        "Phoebe: existing Bean, project ownership, scope and architecture approval. "
        "Codex: implementation, tests/reference, evaluation and documentation assistance. "
        "Voice redesign deferred; no LLM in command interpretation.",
        48,
        118,
        size=15,
        color=MUTED,
    )
    canvas.showPage()

    start(3, "Design decision", "Define order at acceptance; own each device")
    for x, title, body in (
        (48, "Accept", "ID + sequence<br/>Reserve every target"),
        (344, "Wait", "Prior conflicting commands<br/>Sorted device locks"),
        (640, "Execute", "Read → write → confirm<br/>Publish before release"),
    ):
        canvas.setFillColor(HexColor("#eee8dd"))
        canvas.roundRect(x, 294, 272, 117, 8, fill=1, stroke=0)
        paragraph(title, x + 16, 394, 240, size=21, bold=True)
        paragraph(body, x + 16, 359, 240, size=16)
    paragraph(
        "Dependencies always point to earlier sequences: no dependency cycle. "
        "Disjoint targets can run together; whole groups reserve before member work starts.",
        48,
        272,
        size=19,
    )
    item(
        "Alternatives",
        "Global lock: simple, but blocks independent work.<br/>"
        "Version-only polling: drops stale reads, but does not synchronize toggles "
        "or define group acceptance order.",
        48,
        193,
    )
    item(
        "Tradeoff and evidence · e710e0a",
        "More lifecycle bookkeeping; group head-of-line waiting. Preserves "
        "independent overlap. Poll and command ownership share locks; no physical "
        "multi-device transaction is claimed.",
        504,
        193,
    )
    canvas.showPage()

    start(4, "Evaluation decision", "Independent expected results, then measurement")
    paragraph(
        "Pure sequential boolean reference: no scheduler or manager imports. "
        "Compare physical state, cache, outcomes, counts, and every per-device write.",
        48,
        411,
        size=20,
    )
    for x, number, label in (
        (48, "100%", "reference agreement"),
        (344, "100,000", "accepted · 1,000 × 100"),
        (640, "0 / 0 / 0", "lost / duplicate / deadlock"),
    ):
        paragraph(number, x, 327, 272, size=34, color=ACCENT, bold=True)
        paragraph(label, x, 281, 272, size=14, color=MUTED)
    paragraph(
        "303 Python passed, 1 hardware skip · 46 JavaScript passed. "
        "Events force races; fault tests specify cancellation and failure separately.",
        48,
        242,
        size=17,
    )
    for label, value, y, color in (
        ("Serial", serial, 157, MUTED),
        ("Concurrent", concurrent, 113, ACCENT),
    ):
        paragraph(label, 48, y + 19, 135, size=17)
        canvas.setFillColor(color)
        canvas.roundRect(188, y, value * 1.15, 23, 4, fill=1, stroke=0)
        paragraph(f"{value:.1f} ms", 200 + value * 1.15, y + 20, 180, size=17)
    paragraph(
        "Nine repetitions; two 200 ms power writes; immediate confirmation reads. "
        "Concurrent target ≤300 ms passed. Retained parallelism vs a serial baseline.",
        48,
        83,
        size=12,
        color=MUTED,
    )
    canvas.showPage()

    start(5, "Debugging story", "A slow peer let an old poll overwrite new state")
    y = 411
    steps = (
        ("Symptom", "A light's cache returned to OFF after a confirmed ON command."),
        (
            "Reproduce",
            "Poll A captures OFF; hold poll B behind an Event. Command A ON completes. "
            "Release B: the old batch publishes A=OFF.",
        ),
        (
            "Root cause",
            "refresh_all published a gathered batch outside per-device ownership. "
            "The command lock protected only the command path.",
        ),
        (
            "Fix · e710e0a",
            "Each polling read and publication owns the same lock as the complete "
            "command and confirmation; no peer-delayed batch publication.",
        ),
        (
            "Evidence",
            "f824d2b recorded 6 failing / 4 passing backend cases before the fix. "
            "All 10 pass afterward; expected results were retained.",
        ),
    )
    for label, body in steps:
        paragraph(label, 48, y, 165, size=18, color=ACCENT, bold=True)
        bottom = paragraph(body, 225, y, 687, size=18)
        y = bottom - 19
    paragraph(
        "Replay: uv run python scripts/reproduce_concurrency_baseline.py<br/>"
        "Disposable baseline archive; no checkout changes, hardware, or remote access.",
        48,
        88,
        size=13,
        color=MUTED,
    )
    canvas.showPage()

    start(6, "What remains", "Precise guarantees; explicit limits")
    y = item(
        "One process; volatile queue",
        "No cross-worker synchronization or restart durability. Acknowledged work "
        "survives a client disconnect, not a backend crash.",
        48,
        411,
    )
    item(
        "Physical changes are not atomic",
        "Group results can be partial. Cancellation cannot undo a write; native "
        "work is drained before releasing ownership and can delay cleanup.",
        48,
        y,
    )
    y = item(
        "Outside this evaluation",
        "Real lights, microphone/speaker behavior, Dell timing, external controllers, "
        "and a human presentation rehearsal. Optional voice redesign is deferred.",
        504,
        411,
    )
    item(
        "Next engineering step",
        "Rehearse with isolated devices, then validate one physical light. Before "
        "publication: complete content/history privacy review and migrate legacy "
        "plaintext OAuth storage. Nothing was pushed.",
        504,
        y,
    )
    paragraph(
        "Inspectable evidence: docs/concurrency-{baseline,design,results,demo}.md; "
        "evaluation/results/concurrency.json; regression tests and this deck's "
        "editable source in scripts/build_final_slides.py.",
        48,
        111,
        size=15,
        color=MUTED,
    )
    canvas.showPage()
    canvas.save()
    print(f"Wrote six slides to {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/final-writeup.pdf")
    build(parser.parse_args().output)
