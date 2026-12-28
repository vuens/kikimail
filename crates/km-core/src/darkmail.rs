//! 暗色阅读：把邮件自己写死的浅色底去掉，露出阅读区底色。
//!
//! 跟普通版 `kikimail/darkmail.py` 一个思路，不做整页反色（反色会把品牌黄条反成
//! 橄榄绿、深色卡片反成灰白）。这里只在 HTML 文本层面做三件事：
//!
//! 1. `background` / `background-color` 里的**浅色**换成 transparent；
//! 2. `bgcolor="#fff"` 这类老写法同理；
//! 3. 浅色边框换成本程序的线色（深色边框压暗一点）。
//!
//! 文字颜色不在这里改 —— 交给界面上那层 `!important` 的 CSS，才不会把
//! 邮件里的品牌色标题一并抹掉。

use regex::Regex;

/// 相对亮度到这个值算「浅色底」：0.38 能吃掉 #f6f8fc / #eee / #ccc，
/// 又不会把中等灰、品牌蓝误伤成透明
const LIGHT_CUT: f64 = 0.38;

fn named(token: &str) -> Option<(u8, u8, u8)> {
    let t = token.trim().to_ascii_lowercase();
    Some(match t.as_str() {
        "white" | "snow" | "ivory" | "whitesmoke" | "ghostwhite" | "aliceblue" | "honeydew"
        | "mintcream" | "azure" | "seashell" | "floralwhite" | "oldlace" | "linen" | "beige"
        | "cornsilk" | "lemonchiffon" | "lightyellow" | "lightcyan" | "palegoldenrod"
        | "mistyrose" | "lavender" => (255, 255, 255),
        "gainsboro" | "lightgray" | "lightgrey" => (211, 211, 211),
        "silver" => (192, 192, 192),
        "black" => (0, 0, 0),
        "gray" | "grey" => (128, 128, 128),
        "dimgray" | "dimgrey" => (105, 105, 105),
        "darkgray" | "darkgrey" => (169, 169, 169),
        _ => return None,
    })
}

/// `#fff` / `#ffffff` / `rgb(1,2,3)` / `rgba(...)` / 常见色名 → RGB
pub fn parse_color(token: &str) -> Option<(u8, u8, u8)> {
    let t = token.trim().trim_matches('"').trim_matches('\'').to_ascii_lowercase();
    if t.is_empty() {
        return None;
    }
    match t.as_str() {
        "transparent" | "none" | "inherit" | "initial" | "currentcolor" | "unset" => return None,
        _ => {}
    }
    if let Some(h) = t.strip_prefix('#') {
        let chars: Vec<char> = h.chars().collect();
        let hex = |c: char| c.to_digit(16).map(|v| v as u8);
        return match chars.len() {
            3 | 4 => Some((
                hex(chars[0])? * 17,
                hex(chars[1])? * 17,
                hex(chars[2])? * 17,
            )),
            6 | 8 => {
                let s: String = chars[..6].iter().collect();
                Some((
                    u8::from_str_radix(&s[0..2], 16).ok()?,
                    u8::from_str_radix(&s[2..4], 16).ok()?,
                    u8::from_str_radix(&s[4..6], 16).ok()?,
                ))
            }
            _ => None,
        };
    }
    if let Some(inner) = t
        .strip_prefix("rgb(")
        .or_else(|| t.strip_prefix("rgba("))
        .and_then(|r| r.strip_suffix(')'))
    {
        let parts: Vec<&str> = inner
            .split([',', '/', ' '])
            .filter(|p| !p.trim().is_empty())
            .collect();
        if parts.len() < 3 {
            return None;
        }
        let mut out = [0u8; 3];
        for (i, p) in parts.iter().take(3).enumerate() {
            let p = p.trim();
            let v = if let Some(pct) = p.strip_suffix('%') {
                pct.parse::<f64>().ok()? * 2.55
            } else {
                p.parse::<f64>().ok()?
            };
            out[i] = v.clamp(0.0, 255.0).round() as u8;
        }
        return Some((out[0], out[1], out[2]));
    }
    named(&t)
}

fn linear(rgb: (u8, u8, u8)) -> f64 {
    fn ch(c: u8) -> f64 {
        let v = c as f64 / 255.0;
        if v <= 0.04045 {
            v / 12.92
        } else {
            ((v + 0.055) / 1.055).powf(2.4)
        }
    }
    0.2126 * ch(rgb.0) + 0.7152 * ch(rgb.1) + 0.0722 * ch(rgb.2)
}

pub fn is_light(token: &str) -> bool {
    parse_color(token).map(|c| linear(c) >= LIGHT_CUT).unwrap_or(false)
}

/// `#fff !important` 拆成（值, ` !important`）
fn split_important(v: &str) -> (String, String) {
    let t = v.trim();
    let low = t.to_ascii_lowercase();
    if let Some(pos) = low.rfind("!important") {
        let body = t[..pos].trim().to_string();
        let mut imp = String::from(" !important");
        // 原写法里 important 前可能有空格，保持一个空格就够
        if t[pos..].starts_with('!') {
            imp = " !important".into();
        }
        (body, imp)
    } else {
        (t.to_string(), String::new())
    }
}

fn bg_value(value: &str) -> String {
    let (body_s, imp) = split_important(value);
    let v = body_s.trim();
    let low = v.to_ascii_lowercase();
    if low.is_empty() {
        return value.to_string();
    }
    // 渐变：先看里面色标是不是全浅，全浅就整块去掉
    if low.contains("gradient(") {
        let all_light = {
            let mut any = false;
            let mut all = true;
            for m in Regex::new(r"#[0-9a-fA-F]{3,8}|rgba?\([^)]*\)").unwrap().find_iter(v) {
                any = true;
                if !is_light(m.as_str()) {
                    all = false;
                    break;
                }
            }
            any && all
        };
        return if all_light {
            "transparent".into()
        } else {
            value.to_string()
        };
    }
    // 图片背景：图留着，前面垫底的浅色去掉
    if low.contains("url(") {
        if let Some(pos) = low.find("url(") {
            let head = v[..pos].trim();
            if !head.is_empty() && is_light(head) {
                return v[pos..].to_string();
            }
        }
        return value.to_string();
    }
    match parse_color(v) {
        Some(c) => {
            if linear(c) >= LIGHT_CUT {
                format!("transparent{imp}")
            } else {
                // 深色底本来就是深底浅字的设计，原样留着
                value.to_string()
            }
        }
        None => value.to_string(),
    }
}

fn border_value(value: &str, line: &str) -> String {
    let mut changed = false;
    let out: Vec<String> = value
        .split_whitespace()
        .map(|tok| {
            if let Some(c) = parse_color(tok) {
                changed = true;
                if linear(c) >= LIGHT_CUT {
                    line.to_string()
                } else {
                    tok.to_string()
                }
            } else {
                tok.to_string()
            }
        })
        .collect();
    if changed {
        out.join(" ")
    } else {
        value.to_string()
    }
}

/// 暗色下把一段邮件正文改成「深底浅字」的 HTML。已经包过 `km-body` 的原样返回。
///
/// `line` 是替换浅色边框用的线色（跟界面主题一致）。
pub fn darken_html(html: &str, line: &str) -> String {
    if html.trim().is_empty() || html.contains("class=\"km-body\"") {
        return html.to_string();
    }
    // 注意：Rust 的 regex 没有 look-behind，用「前缀捕获」代替 `(?<![-\w])`
    let bg_re = Regex::new(r#"(?i)(^|[^-\w])(background(?:-color)?)\s*:\s*([^;{}"']+)"#).unwrap();
    let border_re = Regex::new(
        r#"(?i)(^|[^-\w])(border(?:-(?:top|right|bottom|left))?(?:-color)?)\s*:\s*([^;{}"']+)"#,
    )
    .unwrap();
    let attr_re = Regex::new(r#"(?i)(\sbgcolor\s*=\s*)("[^"]*"|'[^']*'|[^\s>]+)"#).unwrap();

    let mut out = bg_re
        .replace_all(html, |caps: &regex::Captures| {
            format!("{}{}: {};", &caps[1], &caps[2], bg_value(&caps[3]))
        })
        .to_string();
    out = border_re
        .replace_all(&out, |caps: &regex::Captures| {
            format!("{}{}: {};", &caps[1], &caps[2], border_value(&caps[3], line))
        })
        .to_string();
    out = attr_re
        .replace_all(&out, |caps: &regex::Captures| {
            let raw = caps[2].trim_matches('"').trim_matches('\'');
            match parse_color(raw) {
                Some(c) if linear(c) >= LIGHT_CUT => String::new(), // 浅色底直接去掉
                _ => caps[0].to_string(),
            }
        })
        .to_string();
    format!("<div class=\"km-body\">{out}</div>")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn white_background_becomes_transparent() {
        let html = r#"<div style="background:#ffffff;color:#333">hi</div>"#;
        let out = darken_html(html, "#3b4352");
        assert!(out.contains("background: transparent"), "{out}");
        assert!(out.contains("class=\"km-body\""), "{out}");
    }

    #[test]
    fn dark_background_is_kept() {
        let html = r#"<div style="background:#101820">hi</div>"#;
        let out = darken_html(html, "#3b4352");
        assert!(!out.contains("transparent"), "{out}");
    }

    #[test]
    fn bgcolor_attribute_white_is_dropped() {
        let html = r##"<table bgcolor="#FFFFFF"><tr><td>hi</td></tr></table>"##;
        let out = darken_html(html, "#3b4352");
        assert!(!out.to_ascii_lowercase().contains("bgcolor"), "{out}");
    }

    #[test]
    fn light_border_becomes_line_color() {
        let html = r#"<td style="border:1px solid #eeeeee">x</td>"#;
        let out = darken_html(html, "#3b4352");
        assert!(out.contains("#3b4352"), "{out}");
    }

    #[test]
    fn already_wrapped_is_untouched() {
        let html = r#"<div class="km-body">x</div>"#;
        assert_eq!(darken_html(html, "#3b4352"), html);
    }

    #[test]
    fn color_parsing_variants() {
        assert_eq!(parse_color("#fff"), Some((255, 255, 255)));
        assert_eq!(parse_color("rgb(16, 24, 32)"), Some((16, 24, 32)));
        assert_eq!(parse_color("white"), Some((255, 255, 255)));
        assert!(is_light("#eee"));
        assert!(!is_light("#333"));
    }
}
