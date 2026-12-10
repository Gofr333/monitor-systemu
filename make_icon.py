"""Generuje ikonę aplikacji (icon.ico + icon.png).

Projekt: ciemny "squircle" z głębokim gradientem i delikatną krawędzią,
w tle słupki wykresu, na pierwszym planie świecąca linia pulsu w gradiencie
cyjan -> fiolet -> róż. Małe rozmiary (16-32 px) dostają uproszczoną,
grubszą wersję, żeby były czytelne na pasku zadań i w zasobniku.
"""
from PIL import Image, ImageChops, ImageDraw, ImageFilter

C1, C2, C3 = (56, 189, 248), (129, 140, 248), (244, 114, 182)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def grad3(t):
    return lerp(C1, C2, t * 2) if t < .5 else lerp(C2, C3, (t - .5) * 2)


def h_gradient(S, alpha=255):
    g = Image.new("RGBA", (S, 1))
    for x in range(S):
        g.putpixel((x, 0), grad3(x / (S - 1)) + (alpha,))
    return g.resize((S, S))


def squircle_mask(S, inset, radius):
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).rounded_rectangle([inset, inset, S - inset, S - inset], radius=radius, fill=255)
    return m


def render(S=1024, simple=False):
    sc = S / 1024
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    inset, rad = int(36 * sc), int(232 * sc)
    mask = squircle_mask(S, inset, rad)

    # tło: ciemny gradient po przekątnej + poświata w rogu
    bgc = Image.new("RGBA", (S, S))
    px = bgc.load()
    a, b = (27, 33, 64), (8, 11, 24)
    for y in range(S):
        for x in range(S):
            t = min(1, (x * .35 + y * .65) / S)
            px[x, y] = lerp(a, b, t) + (255,)
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([int(-200 * sc), int(-260 * sc), int(700 * sc), int(560 * sc)], fill=(56, 189, 248, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(160 * sc))
    bgc = Image.alpha_composite(bgc, glow)
    img.paste(bgc, (0, 0), mask)

    # krawędź (jasna u góry, ciemniejąca w dół)
    edge = Image.new("L", (S, S), 0)
    w = max(2, int(10 * sc))
    ImageDraw.Draw(edge).rounded_rectangle([inset, inset, S - inset, S - inset], radius=rad, outline=255, width=w)
    shade = Image.linear_gradient("L").resize((S, S)).point(lambda v: int(150 - v * .5))
    edge = ImageChops.multiply(edge, shade)
    img.paste(Image.new("RGBA", (S, S), (255, 255, 255, 255)), (0, 0), edge)

    if not simple:
        # słupki wykresu w tle
        bars = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(bars)
        bw, base = int(92 * sc), int(820 * sc)
        for i, hgt in enumerate([170, 290, 220, 380, 300]):
            x0 = int((190 + i * 136) * sc)
            col = grad3(i / 4) + (60,)
            d.rounded_rectangle([x0, base - int(hgt * sc), x0 + bw, base], radius=int(22 * sc), fill=col)
        img = Image.alpha_composite(img, Image.composite(bars, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))

    # linia pulsu: maska -> gradient + poświata
    pts = [(150, 540), (330, 540), (420, 300), (560, 760), (660, 470), (720, 540), (874, 540)]
    pts = [(int(x * sc), int(y * sc)) for x, y in pts]
    lw = int((96 if simple else 74) * sc)
    line = Image.new("L", (S, S), 0)
    ld = ImageDraw.Draw(line)
    ld.line(pts, fill=255, width=lw, joint="curve")
    for p in (pts[0], pts[-1]):
        r = lw // 2
        ld.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=255)
    col = h_gradient(S)
    halo = line.filter(ImageFilter.GaussianBlur(46 * sc)).point(lambda v: int(v * .9))
    img = Image.alpha_composite(img, Image.composite(col, Image.new("RGBA", (S, S), (0, 0, 0, 0)), ImageChops.multiply(halo, mask)))
    img = Image.alpha_composite(img, Image.composite(col, Image.new("RGBA", (S, S), (0, 0, 0, 0)), line))
    # jasny rdzeń linii
    core = Image.new("L", (S, S), 0)
    ImageDraw.Draw(core).line(pts, fill=110, width=max(1, lw // 4), joint="curve")
    core = core.filter(ImageFilter.GaussianBlur(4 * sc))
    img.paste(Image.new("RGBA", (S, S), (255, 255, 255, 255)), (0, 0), core)
    # kropka "na żywo" na końcu
    ex, ey = pts[-1]
    r = int(40 * sc) if not simple else int(52 * sc)
    dot = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(dot).ellipse([ex - r, ey - r, ex + r, ey + r], fill=(255, 255, 255, 255))
    img = Image.alpha_composite(img, dot)
    return img


big = render(1024)
small = render(1024, simple=True)
sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
frames = [(small if s <= 32 else big).resize((s, s), Image.LANCZOS) for s in sizes]
frames[-1].save("icon.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
big.resize((512, 512), Image.LANCZOS).save("icon.png")
# podgląd wszystkich rozmiarów na ciemnym i jasnym tle
prev = Image.new("RGBA", (900, 330), (32, 34, 40, 255))
ImageDraw.Draw(prev).rectangle([0, 165, 900, 330], fill=(236, 238, 243, 255))
x = 20
for f, s in zip(frames, sizes):
    for y0 in (20, 185):
        prev.alpha_composite(f, (x, y0 + (128 - s) // 2 if s <= 128 else y0))
    x += min(s, 256) + 18
prev.save("icon_preview.png")
print("ok")
