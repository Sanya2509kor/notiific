"""Генерация иконок «Мой день» (Notific) (запускается один раз, результат лежит в static/daybook/icons)."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "daybook" / "static" / "daybook" / "icons"
OUT.mkdir(parents=True, exist_ok=True)


def rounded_mask(size, radius):
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return mask


def make_icon(size, rounded=True, glyph_scale=1.0):
    S = 4  # supersampling
    W = size * S
    img = Image.new("RGBA", (W, W), (250, 86, 32, 255))
    # Мягкие цветовые пятна для «сочного» градиента
    glow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-W * 0.35, -W * 0.45, W * 0.85, W * 0.65], fill=(255, 186, 104, 255))
    glow = glow.filter(ImageFilter.GaussianBlur(W * 0.22))
    img = Image.alpha_composite(img, glow)

    shade = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    sd.ellipse([W * 0.35, W * 0.55, W * 1.4, W * 1.45], fill=(224, 62, 20, 170))
    shade = shade.filter(ImageFilter.GaussianBlur(W * 0.25))
    img = Image.alpha_composite(img, shade)

    draw = ImageDraw.Draw(img)

    def pt(x, y):
        # Масштабируем глиф относительно центра для maskable-версии
        cx, cy = 0.5, 0.5
        return ((cx + (x - cx) * glyph_scale) * W, (cy + (y - cy) * glyph_scale) * W)

    # Белая галочка
    stroke = int(W * 0.094 * glyph_scale)
    p1, p2, p3 = pt(0.245, 0.525), pt(0.425, 0.700), pt(0.745, 0.345)
    draw.line([p1, p2, p3], fill=(255, 253, 248, 255), width=stroke, joint="curve")
    r = stroke / 2
    for px, py in (p1, p2, p3):
        draw.ellipse([px - r, py - r, px + r, py + r], fill=(255, 253, 248, 255))

    # Точка-уведомление
    dx, dy = pt(0.790, 0.225)
    dr = W * 0.058 * glyph_scale
    draw.ellipse([dx - dr, dy - dr, dx + dr, dy + dr], fill=(255, 253, 248, 255))

    img = img.resize((size, size), Image.LANCZOS)
    if rounded:
        mask = rounded_mask(size, int(size * 0.225))
        img.putalpha(mask)
    return img


def save(img, name):
    path = OUT / name
    img.save(path, "PNG", optimize=True)
    print("saved", path.name, img.size)


save(make_icon(192), "icon-192.png")
save(make_icon(512), "icon-512.png")
save(make_icon(512, rounded=False, glyph_scale=0.70), "icon-maskable-512.png")
save(make_icon(180, rounded=False, glyph_scale=0.92), "apple-touch-icon.png")
save(make_icon(64), "favicon.png")
save(make_icon(32), "favicon-32.png")
