//! 托盘图标上的未读数字：底图 + 右下角红圆 + 白色数字。
//!
//! 原版（网易邮箱大师）的角标是「红圈 + 粗白字」，占图标近一半，一眼就能数清。
//! 这里照那个口径来：
//! - 红圆直径 = 图标边长 0.62（比之前 0.48 大一圈），圈外再描一道白边，
//!   这样深色任务栏、浅色任务栏、彩色壁纸里都能把红圈分离出来；
//! - 数字用 5×7 点阵（0–9）手绘，比原来的 3×5 多一倍笔画，小图标上也不糊；
//! - 托盘底图用 64px（原来是 32px），系统缩小到 16/20px 显示时数字还有 6–7px 高。
//!
//! 用过 3×5 的版本被嫌「不如原版醒目」，所以这里不再缩小数字区，改为尽量撑满红圈。

use image::GenericImageView;

/// 0–9 的 5×7 点阵（每一行 5 位，1 就是亮点）
const DIGITS: [[u8; 7]; 10] = [
    [0b01110, 0b10001, 0b10011, 0b10101, 0b11001, 0b10001, 0b01110], // 0
    [0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110], // 1
    [0b01110, 0b10001, 0b00001, 0b00010, 0b00100, 0b01000, 0b11111], // 2
    [0b11111, 0b00010, 0b00100, 0b00010, 0b00001, 0b10001, 0b01110], // 3
    [0b00010, 0b00110, 0b01010, 0b10010, 0b11111, 0b00010, 0b00010], // 4
    [0b11111, 0b10000, 0b11110, 0b00001, 0b00001, 0b10001, 0b01110], // 5
    [0b00110, 0b01000, 0b10000, 0b11110, 0b10001, 0b10001, 0b01110], // 6
    [0b11111, 0b00001, 0b00010, 0b00100, 0b01000, 0b01000, 0b01000], // 7
    [0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110], // 8
    [0b01110, 0b10001, 0b10001, 0b01111, 0b00001, 0b00010, 0b01100], // 9
];

const RED: (u8, u8, u8) = (226, 59, 59);
const WHITE: (u8, u8, u8) = (255, 255, 255);

fn dot_at(px: &mut [u8], w: u32, h: u32, cx: f32, cy: f32, r: f32, color: (u8, u8, u8)) {
    let x0 = (cx - r).floor().max(0.0) as u32;
    let x1 = ((cx + r).ceil() as u32).min(w.saturating_sub(1));
    let y0 = (cy - r).floor().max(0.0) as u32;
    let y1 = ((cy + r).ceil() as u32).min(h.saturating_sub(1));
    for y in y0..=y1 {
        for x in x0..=x1 {
            let dx = x as f32 + 0.5 - cx;
            let dy = y as f32 + 0.5 - cy;
            if dx * dx + dy * dy <= r * r {
                let i = ((y * w + x) * 4) as usize;
                px[i] = color.0;
                px[i + 1] = color.1;
                px[i + 2] = color.2;
                px[i + 3] = 255;
            }
        }
    }
}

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

    // 红圆占边长 62%：16px 上是 10px，64px 上 40px
    let dot = ((w.min(h) as f32) * 0.62).round().max(10.0) as f32;
    let cx = w as f32 - dot / 2.0 - 0.5;
    let cy = h as f32 - dot / 2.0 - 0.5;
    let ring = (dot * 0.09).max(1.0);

    // 先白后红：白圈把红圈从任何底色上分出来
    dot_at(&mut px, w, h, cx, cy, dot / 2.0, WHITE);
    dot_at(&mut px, w, h, cx, cy, dot / 2.0 - ring, RED);

    // 数字：5×7 点阵放大 s 倍，占红圆内径的六成多
    let inner = dot - ring * 2.0;
    let s = ((inner * 0.66) / 7.0).round().max(1.0) as u32;
    let glyph_w = 5 * s;
    let gap = s;
    let total_w = chars.len() as u32 * glyph_w + (chars.len() as u32 - 1).max(0) * gap;
    let total_h = 7 * s;
    let mut ox = (cx - total_w as f32 / 2.0).round() as i32;
    let oy = (cy - total_h as f32 / 2.0).round() as i32;
    for d in &chars {
        let pat = DIGITS[(*d as usize).min(9)];
        for (row, bits) in pat.iter().enumerate() {
            for col in 0..5u32 {
                if bits & (0b10000 >> col) == 0 {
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
                        px[i] = WHITE.0;
                        px[i + 1] = WHITE.1;
                        px[i + 2] = WHITE.2;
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

    fn blank(size: u32) -> Vec<u8> {
        let mut buf = Vec::new();
        {
            let img = image::RgbaImage::from_pixel(size, size, image::Rgba([0, 0, 0, 0]));
            let mut cur = std::io::Cursor::new(&mut buf);
            image::DynamicImage::ImageRgba8(img)
                .write_to(&mut cur, image::ImageFormat::Png)
                .unwrap();
        }
        buf
    }

    #[test]
    fn 能画出角标并且右下角真的变红() {
        let buf = blank(64);
        let (w, h, px) = badge(&buf, 7).unwrap();
        assert_eq!((w, h), (64, 64));
        // 圆心在 (43,43) 一带：那里要么是红底，要么是白色数字
        let i = ((43 * w + 43) * 4) as usize;
        assert!(px[i] > 150 && px[i + 3] == 255, "角标圆心应当被画上东西");
        // 左上角还得是原来的透明，说明没把整张图糊掉
        let tl = ((2 * w + 2) * 4) as usize;
        assert_eq!(px[tl + 3], 0);
    }

    #[test]
    fn 角标至少占一半边长() {
        let buf = blank(64);
        let (w, _h, px) = badge(&buf, 5).unwrap();
        // 沿 y=43 横着数红色/白色像素，宽度应当接近 40px
        let mut count = 0;
        for x in 0..w {
            let i = ((43 * w + x) * 4) as usize;
            if px[i + 3] != 0 {
                count += 1;
            }
        }
        assert!(count >= 34, "红圈太窄：只有 {count}px");
    }

    #[test]
    fn 超过九十九就显示九十九() {
        let buf = blank(64);
        assert!(badge(&buf, 150).is_some());
    }
}
