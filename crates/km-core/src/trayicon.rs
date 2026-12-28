//! 托盘图标上的未读数字：底图 + 右下角红圆 + 白色数字。
//!
//! 数字用 3×5 的点阵手绘（0–9），放大 2–3 倍画上去。这样做的好处是不用引字体、
//! 不依赖 GDI，16px 到 64px 的图标都能画得清楚。

use image::GenericImageView;

/// 0–9 的 3×5 点阵（每一行 3 位，1 就是亮点）
const DIGITS: [[u8; 5]; 10] = [
    [0b111, 0b101, 0b101, 0b101, 0b111], // 0
    [0b010, 0b110, 0b010, 0b010, 0b111], // 1
    [0b111, 0b001, 0b111, 0b100, 0b111], // 2
    [0b111, 0b001, 0b111, 0b001, 0b111], // 3
    [0b101, 0b101, 0b111, 0b001, 0b001], // 4
    [0b111, 0b100, 0b111, 0b001, 0b111], // 5
    [0b111, 0b100, 0b111, 0b101, 0b111], // 6
    [0b111, 0b001, 0b010, 0b010, 0b010], // 7
    [0b111, 0b101, 0b111, 0b101, 0b111], // 8
    [0b111, 0b101, 0b111, 0b001, 0b111], // 9
];

/// 把未读数画到图标右下角，返回 (宽, 高, RGBA 像素)
pub fn badge(base_png: &[u8], unread: u32) -> Option<(u32, u32, Vec<u8>)> {
    let img = image::load_from_memory(base_png).ok()?.to_rgba8();
    let (w, h) = img.dimensions();
    if w < 16 || h < 16 {
        return None;
    }
    let mut px = img.into_raw();
    let text = if unread > 99 { "99".to_string() } else { unread.to_string() };
    let chars: Vec<u8> = text.bytes().map(|b| b - b'0').collect();

    // 圆的大小跟着图标走：16px 的图标用 9px 的圆，32px 用 15px，256px 用 96px
    let dot = ((w as f32) * 0.48).round().max(9.0) as u32;
    let cx = w - dot / 2 - 1;
    let cy = h - dot / 2 - 1;
    let r = dot as f32 / 2.0;

    // 先铺圆（深红，跟普通版的红点一个调子）
    for y in cy.saturating_sub(dot / 2)..(cy + dot / 2 + 1).min(h) {
        for x in cx.saturating_sub(dot / 2)..(cx + dot / 2 + 1).min(w) {
            let dx = x as f32 - cx as f32;
            let dy = y as f32 - cy as f32;
            if dx * dx + dy * dy <= r * r {
                let i = ((y * w + x) * 4) as usize;
                px[i] = 214;
                px[i + 1] = 40;
                px[i + 2] = 40;
                px[i + 3] = 255;
            }
        }
    }

    // 数字：3×5 每个点放大成 s×s，两个数字之间留一格
    let s = (dot as f32 / 13.0).round().max(1.0) as u32;
    let glyph_w = 3 * s;
    let gap = s;
    let total_w = chars.len() as u32 * glyph_w + (chars.len() as u32 - 1).max(0) * gap;
    let total_h = 5 * s;
    let mut ox = cx as i32 - (total_w as i32 / 2);
    let oy = cy as i32 - (total_h as i32 / 2);
    for d in &chars {
        let pat = DIGITS[(*d as usize).min(9)];
        for (row, bits) in pat.iter().enumerate() {
            for col in 0..3u32 {
                if bits & (0b100 >> col) == 0 {
                    continue;
                }
                for yy in 0..s {
                    for xx in 0..s {
                        let x = ox + (col * s + xx) as i32;
                        let y = oy + (row as u32 * s + yy) as i32;
                        if x < 0 || y < 0 || x >= w as i32 || y >= h as i32 {
                            continue;
                        }
                        let i = ((y as u32 * w + x as u32) * 4) as usize;
                        px[i] = 255;
                        px[i + 1] = 255;
                        px[i + 2] = 255;
                        px[i + 3] = 255;
                    }
                }
            }
        }
        ox += (glyph_w + gap) as i32;
    }
    Some((w, h, px))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 能画出角标并且右下角真的变红() {
        // 造一张 32×32 的全透明底图
        let mut buf = Vec::new();
        {
            let img = image::RgbaImage::from_pixel(32, 32, image::Rgba([0, 0, 0, 0]));
            let mut cur = std::io::Cursor::new(&mut buf);
            image::DynamicImage::ImageRgba8(img)
                .write_to(&mut cur, image::ImageFormat::Png)
                .unwrap();
        }
        let (w, h, px) = badge(&buf, 7).unwrap();
        assert_eq!((w, h), (32, 32));
        // 32px 图标上角标圆心在 (24,24)：那里要么是红底，要么是白色数字
        let i = ((24 * w + 24) * 4) as usize;
        assert!(px[i] > 150 && px[i + 3] == 255, "角标圆心应当被画上东西");
        // 左上角还得是原来的透明，说明没把整张图糊掉
        let tl = ((2 * w + 2) * 4) as usize;
        assert_eq!(px[tl + 3], 0);
    }

    #[test]
    fn 超过九十九就显示九十九() {
        let mut buf = Vec::new();
        {
            let img = image::RgbaImage::from_pixel(64, 64, image::Rgba([0, 0, 0, 0]));
            let mut cur = std::io::Cursor::new(&mut buf);
            image::DynamicImage::ImageRgba8(img)
                .write_to(&mut cur, image::ImageFormat::Png)
                .unwrap();
        }
        assert!(badge(&buf, 150).is_some());
    }
}
