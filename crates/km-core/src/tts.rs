//! 朗读：借 Windows 自带的 SAPI（System.Speech）念邮件正文。
//!
//! 不引入 TTS 引擎依赖：起一个隐藏窗口的 PowerShell，用异步 Speak 念，
//! 进程在念完之前一直活着——这样「停止」就是杀掉它，干净利落。

use std::process::{Child, Command, Stdio};

use crate::error::{Error, Result};

/// 念一段文字，返回子进程（调用方拿着它，想停就 kill）
pub fn speak(text: &str) -> Result<Child> {
    let text = text.trim();
    if text.is_empty() {
        return Err(Error::Other("没有可朗读的正文".into()));
    }
    // 太长的正文先截断：SAPI 一次念几万字会卡住，正文前 8000 字够听了
    let clipped: String = text.chars().take(8000).collect();
    let txt = std::env::temp_dir().join(format!("km-tts-{}.txt", std::process::id()));
    std::fs::write(&txt, clipped)?;

    // 单引号路径要转义成 PowerShell 里的双写
    let path = txt.to_string_lossy().replace('\'', "''");
    let script = format!(
        "Add-Type -AssemblyName System.Speech; \
         $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; \
         $s.Rate = 0; \
         $s.SpeakAsync([IO.File]::ReadAllText('{path}')); \
         while ($s.State -eq 'Speaking') {{ Start-Sleep -Milliseconds 200 }}"
    );

    #[cfg(windows)]
    let mut cmd = {
        use std::os::windows::process::CommandExt;
        let mut c = Command::new("powershell");
        c.arg("-NoProfile")
            .arg("-NonInteractive")
            .arg("-WindowStyle")
            .arg("Hidden")
            .arg("-Command")
            .arg(&script);
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        c.creation_flags(CREATE_NO_WINDOW);
        c
    };
    #[cfg(not(windows))]
    let mut cmd = {
        let mut c = Command::new("say");
        c.arg(&clipped);
        c
    };

    let child = cmd.stdout(Stdio::null()).stderr(Stdio::null()).spawn()?;
    Ok(child)
}

/// 正文念之前把 HTML 标签去掉、留点语气停顿
pub fn plain_for_speech(html_or_text: &str, is_html: bool) -> String {
    let text = if is_html { crate::translate::html_to_text(html_or_text) } else { html_or_text.to_string() };
    text.replace('\u{00a0}', " ").trim().to_string()
}
