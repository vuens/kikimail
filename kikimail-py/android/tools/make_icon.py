"""生成 KikiMail 安卓启动图标（无外部依赖，仅用 Pillow 画几何图形）。"""
import os

from PIL import Image, ImageDraw

SIZE = 512
DENSITIES = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}
ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "res")


def make_master():
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 圆角底板 + 竖向渐变
    radius = int(SIZE * 0.22)
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, SIZE - 1, SIZE - 1], radius=radius, fill=255)

    top = (58, 122, 244)
    bottom = (24, 74, 180)
    grad = Image.new("RGB", (1, SIZE))
    for y in range(SIZE):
        t = y / (SIZE - 1)
        grad.putpixel((0, y), (
            int(top[0] + (bottom[0] - top[0]) * t),
            int(top[1] + (bottom[1] - top[1]) * t),
            int(top[2] + (bottom[2] - top[2]) * t),
        ))
    grad = grad.resize((SIZE, SIZE))
    img.paste(grad, (0, 0), mask)

    # 信封
    left, right = SIZE * 0.20, SIZE * 0.80
    t, b = SIZE * 0.30, SIZE * 0.71
    draw.rounded_rectangle([left, t, right, b], radius=int(SIZE * 0.045), fill=(255, 255, 255, 255))
    # 信封折线
    draw.line([left + SIZE * 0.02, t + SIZE * 0.02, SIZE * 0.5, SIZE * 0.545], fill=(58, 122, 244, 255),
              width=int(SIZE * 0.035), joint="curve")
    draw.line([right - SIZE * 0.02, t + SIZE * 0.02, SIZE * 0.5, SIZE * 0.545], fill=(58, 122, 244, 255),
              width=int(SIZE * 0.035), joint="curve")

    # 右上角聚合小点（三个账户）
    for i, (cx, cy) in enumerate([(0.705, 0.255), (0.775, 0.315), (0.845, 0.375)]):
        r = SIZE * 0.032
        draw.ellipse([SIZE * cx - r, SIZE * cy - r, SIZE * cx + r, SIZE * cy + r],
                     fill=(255, 255, 255, 255) if i else (255, 214, 102, 255))
    return img


def main():
    master = make_master()
    for folder, px in DENSITIES.items():
        out_dir = os.path.join(ROOT, folder)
        os.makedirs(out_dir, exist_ok=True)
        master.resize((px, px), Image.LANCZOS).save(os.path.join(out_dir, "ic_launcher.png"))
        print("wrote", os.path.join(out_dir, "ic_launcher.png"))


if __name__ == "__main__":
    main()
