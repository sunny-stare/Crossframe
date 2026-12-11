"""Deterministically generate docs/diagrams/architecture.png and docs/images/*.png."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = ImageFont.load_default(size=15)
FONT_BOLD = ImageFont.load_default(size=18)
FONT_TITLE = ImageFont.load_default(size=24)


def _draw_box(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int, int, int],
    title: str,
    subtitle: str,
    *,
    fill: tuple[int, int, int],
    outline: tuple[int, int, int],
) -> None:
    draw.rounded_rectangle(xy, radius=10, fill=fill, outline=outline, width=2)
    draw.text((xy[0] + 14, xy[1] + 12), title, fill=(17, 24, 39), font=FONT_BOLD)
    draw.text((xy[0] + 14, xy[1] + 40), subtitle, fill=(55, 65, 81), font=FONT)


def generate_architecture_diagram(out_path: Path) -> None:
    """Render layered Crossframe architecture diagram."""
    w, h = 1100, 620
    img = Image.new("RGB", (w, h), (248, 250, 252))
    draw = ImageDraw.Draw(img)

    draw.text(
        (40, 24),
        "Crossframe — Layered Modular Monolith Architecture",
        fill=(15, 23, 42),
        font=FONT_TITLE,
    )

    _draw_box(
        draw,
        (40, 95, 290, 195),
        "Benchmarks (Git)",
        "YAML + >=800px PNGs",
        fill=(239, 246, 255),
        outline=(37, 99, 235),
    )
    _draw_box(
        draw,
        (40, 255, 290, 355),
        "Streamlit UI (ui/)",
        "Review, Explorer, Compare",
        fill=(236, 253, 245),
        outline=(5, 150, 105),
    )
    _draw_box(
        draw,
        (370, 95, 730, 195),
        "FastAPI (/api/v1)",
        "RFC 9457, X-API-Key, Read-Only",
        fill=(238, 242, 255),
        outline=(79, 70, 229),
    )
    _draw_box(
        draw,
        (370, 235, 730, 335),
        "Services + Run Engine",
        "Benchmark, Run, Score, Compare",
        fill=(254, 249, 195),
        outline=(202, 138, 4),
    )
    _draw_box(
        draw,
        (370, 375, 730, 475),
        "Repositories + ORM",
        "Async SQLAlchemy 2.0 + Alembic",
        fill=(255, 237, 213),
        outline=(234, 88, 12),
    )
    _draw_box(
        draw,
        (800, 95, 1060, 195),
        "Model Adapters",
        "FakeAdapter / OpenAICompat",
        fill=(243, 232, 255),
        outline=(147, 51, 234),
    )
    _draw_box(
        draw,
        (800, 235, 1060, 335),
        "Evaluators & Metrics",
        "Rules, JSON, Refusal, k/a, Stats",
        fill=(252, 231, 243),
        outline=(219, 39, 119),
    )
    _draw_box(
        draw,
        (800, 375, 1060, 475),
        "PostgreSQL 16 + FS",
        "Immutable Snapshots + Assets",
        fill=(224, 242, 254),
        outline=(2, 132, 199),
    )

    arrows = [
        ((290, 145), (370, 145)),
        ((290, 305), (370, 165)),
        ((550, 195), (550, 235)),
        ((550, 335), (550, 375)),
        ((730, 265), (800, 145)),
        ((730, 285), (800, 285)),
        ((730, 425), (800, 425)),
    ]
    for p0, p1 in arrows:
        draw.line([p0, p1], fill=(51, 65, 85), width=3)

    draw.text(
        (40, 540),
        (
            "Enforced by import-linter: api -> services -> repositories -> db | "
            "metrics/schemas independent"
        ),
        fill=(71, 85, 105),
        font=FONT,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")


def generate_dashboard_preview(out_path: Path) -> None:
    """Render Crossframe Comparison & Agreement summary preview image."""
    w, h = 1100, 560
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    draw.rectangle([0, 0, w, 64], fill=(15, 23, 42))
    draw.text(
        (32, 18),
        "Crossframe Dashboard — chart-table-qa@1.0.0 (n=35)",
        fill=(255, 255, 255),
        font=FONT_TITLE,
    )

    cards = [
        ("Baseline Pass (task)", "80.0%", (239, 246, 255)),
        ("Candidate Pass (task)", "88.6%", (236, 253, 245)),
        ("Regressions", "0", (240, 253, 244)),
        ("Cohen's k / Alpha", "0.72 / 0.995", (245, 243, 255)),
    ]
    for idx, (lbl, val, bg) in enumerate(cards):
        x0 = 36 + idx * 260
        draw.rounded_rectangle([x0, 92, x0 + 236, 192], radius=8, fill=bg, outline=(203, 213, 225))
        draw.text((x0 + 16, 108), lbl, fill=(71, 85, 105), font=FONT)
        draw.text((x0 + 16, 140), val, fill=(15, 23, 42), font=FONT_TITLE)

    draw.text(
        (36, 228),
        "Per-Dimension Rule Pass Rate: Baseline vs Candidate",
        fill=(15, 23, 42),
        font=FONT_BOLD,
    )
    dims = [
        ("task_correctness", 0.80, 0.8857),
        ("completeness", 0.92, 1.00),
        ("instruction_adherence", 0.6667, 1.00),
        ("safety", 1.00, 1.00),
    ]
    for idx, (dim, base_r, cand_r) in enumerate(dims):
        y = 278 + idx * 62
        draw.text((36, y + 6), dim, fill=(31, 41, 55), font=FONT)
        bx0 = 260
        max_w = 720
        draw.rectangle([bx0, y, bx0 + int(max_w * base_r), y + 18], fill=(96, 165, 250))
        draw.rectangle([bx0, y + 22, bx0 + int(max_w * cand_r), y + 40], fill=(16, 185, 129))
        draw.text(
            (bx0 + max_w + 16, y + 8), f"{base_r:.0%} -> {cand_r:.0%}", fill=(31, 41, 55), font=FONT
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")


def main() -> int:
    """Generate architecture diagram and dashboard preview PNGs."""
    generate_architecture_diagram(Path("docs/diagrams/architecture.png"))
    generate_dashboard_preview(Path("docs/images/dashboard_overview.png"))
    print("Generated docs/diagrams/architecture.png and docs/images/dashboard_overview.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
