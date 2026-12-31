"""生成 Windows 用的 .ico（多尺寸）和仓库里的 logo.png。"""

import os

from PIL import Image, ImageDraw

SIZE = 512
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")


def make_master():
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, SIZE - 1, SIZE - 1],
                                           radius=int(SIZE * 0.22), fill=255)

    top, bottom = (58, 122, 244), (24, 74, 180)
    grad = Image.new("RGB", (1, SIZE))
    for y in range(SIZE):
        t = y / (SIZE - 1)
        grad.putpixel((0, y), (int(top[0] + (bottom[0] - top[0]) * t),
                               int(top[1] + (bottom[1] - top[1]) * t),
                               int(top[2] + (bottom[2] - top[2]) * t)))
    img.paste(grad.resize((SIZE, SIZE)), (0, 0), mask)

    draw = ImageDraw.Draw(img)
    left, right, t, b = SIZE * 0.20, SIZE * 0.80, SIZE * 0.30, SIZE * 0.71
    draw.rounded_rectangle([left, t, right, b], radius=int(SIZE * 0.045),
                           fill=(255, 255, 255, 255))
    draw.line([left + SIZE * 0.02, t + SIZE * 0.02, SIZE * 0.5, SIZE * 0.545],
              fill=(58, 122, 244, 255), width=int(SIZE * 0.035), joint="curve")
    draw.line([right - SIZE * 0.02, t + SIZE * 0.02, SIZE * 0.5, SIZE * 0.545],
              fill=(58, 122, 244, 255), width=int(SIZE * 0.035), joint="curve")
    for i, (cx, cy) in enumerate([(0.705, 0.255), (0.775, 0.315), (0.845, 0.375)]):
        r = SIZE * 0.032
        draw.ellipse([SIZE * cx - r, SIZE * cy - r, SIZE * cx + r, SIZE * cy + r],
                     fill=(255, 255, 255, 255) if i else (255, 214, 102, 255))
    return img


def main():
    os.makedirs(ASSETS, exist_ok=True)
    master = make_master()
    png = os.path.join(ASSETS, "logo.png")
    master.resize((256, 256), Image.LANCZOS).save(png)
    ico = os.path.join(ASSETS, "kikimail.ico")
    master.save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", png)
    print("wrote", ico)


if __name__ == "__main__":
    main()
