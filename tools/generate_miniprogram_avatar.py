from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "miniprogram-avatar.png"

SCALE = 4
SIZE = 1024
CANVAS = SIZE * SCALE

PAPER = (243, 238, 227)
PAPER_LIGHT = (255, 251, 241)
PAPER_WARM = (232, 218, 196)
INK = (35, 31, 24)
INK_DEEP = (25, 22, 17)
TOMATO = (184, 67, 40)
GOLD = (198, 146, 69)
SAGE = (111, 131, 91)


def px(value: float) -> int:
    return round(value * SCALE)


def build_background() -> Image.Image:
    image = Image.new("RGB", (CANVAS, CANVAS), PAPER)

    # Soft diagonal paper wash, kept deliberately quiet so the mark reads at
    # small avatar sizes.
    glow = Image.new("L", (CANVAS, CANVAS), 0)
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse(
        (px(-240), px(-310), px(750), px(680)),
        fill=150,
    )
    glow = glow.filter(ImageFilter.GaussianBlur(px(180)))
    light_layer = Image.new("RGB", image.size, PAPER_LIGHT)
    image = Image.composite(light_layer, image, glow)

    shade = Image.new("L", (CANVAS, CANVAS), 0)
    shade_draw = ImageDraw.Draw(shade)
    shade_draw.ellipse(
        (px(610), px(570), px(1260), px(1220)),
        fill=95,
    )
    shade = shade.filter(ImageFilter.GaussianBlur(px(210)))
    shade_layer = Image.new("RGB", image.size, PAPER_WARM)
    image = Image.composite(shade_layer, image, shade)
    return image


def build_card() -> Image.Image:
    card = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    mask = Image.new("L", (CANVAS, CANVAS), 0)
    mask_draw = ImageDraw.Draw(mask)

    left, top, right, bottom = px(164), px(164), px(860), px(860)
    radius = px(174)
    mask_draw.rounded_rectangle(
        (left, top, right, bottom),
        radius=radius,
        fill=255,
    )

    gradient = Image.new("RGBA", (CANVAS, CANVAS), INK + (255,))
    grad_draw = ImageDraw.Draw(gradient)
    for y in range(top, bottom + 1):
        t = (y - top) / max(1, bottom - top)
        color = tuple(
            round(INK[i] * (1 - t) + INK_DEEP[i] * t)
            for i in range(3)
        )
        grad_draw.line((left, y, right, y), fill=color + (255,))
    card = Image.composite(gradient, card, mask)

    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle(
        (left + px(16), top + px(16), right - px(16), bottom - px(16)),
        radius=radius - px(16),
        outline=(243, 238, 227, 32),
        width=px(3),
    )
    return card


def draw_mark(image: Image.Image) -> None:
    draw = ImageDraw.Draw(image, "RGBA")

    # The main glyph comes from the existing "灶" brand mark.
    font = ImageFont.truetype(
        str(Path("C:/Windows/Fonts/simsunb.ttf")),
        px(372),
    )
    glyph = "灶"
    box = draw.textbbox((0, 0), glyph, font=font)
    text_w = box[2] - box[0]
    text_h = box[3] - box[1]
    text_x = (CANVAS - text_w) / 2 - box[0]
    text_y = px(444) - text_h / 2 - box[1]
    draw.text((text_x, text_y), glyph, font=font, fill=PAPER)

    # Three ingredients-like accents make the mark feel like a weekly menu
    # without introducing text that would disappear at icon sizes.
    dot_y = px(681)
    for x, color in (
        (px(462), TOMATO),
        (px(512), GOLD),
        (px(562), SAGE),
    ):
        draw.rounded_rectangle(
            (x - px(15), dot_y - px(5), x + px(15), dot_y + px(5)),
            radius=px(5),
            fill=color + (255,),
        )

    # A single warm-red day marker, echoing a calendar pinned to today.
    cx, cy, r = px(760), px(264), px(37)
    draw.ellipse(
        (cx - r, cy - r, cx + r, cy + r),
        fill=TOMATO + (255,),
        outline=PAPER_LIGHT + (255,),
        width=px(5),
    )
    draw.ellipse(
        (cx - px(8), cy - px(8), cx + px(8), cy + px(8)),
        fill=PAPER_LIGHT + (255,),
    )


def main() -> None:
    image = build_background().convert("RGBA")

    # A soft, low shadow gives the seal depth without making it glossy.
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)
    shadow_draw.rounded_rectangle(
        (px(172), px(188), px(868), px(884)),
        radius=px(174),
        fill=(41, 31, 18, 105),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(px(28)))
    image = Image.alpha_composite(image, shadow)

    image = Image.alpha_composite(image, build_card())
    draw_mark(image)

    image = image.convert("RGB").resize(
        (SIZE, SIZE),
        Image.Resampling.LANCZOS,
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(OUTPUT, "PNG", optimize=True)
    print(OUTPUT)


if __name__ == "__main__":
    main()
