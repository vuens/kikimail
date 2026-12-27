"""Windows 朗读：直接用系统自带的 .NET System.Speech（SAPI），不引第三方依赖。

做法：把正文写进临时 txt（UTF-8），再起一个隐藏窗口的 powershell 读它并 Speak。
句柄留着，点「停止朗读」就 terminate，临时文件顺手删掉。
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile

_CREATE_NO_WINDOW = 0x08000000

_PS = (
    "Add-Type -AssemblyName System.Speech;"
    "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
    "if ($env:KIKI_TTS_RATE) { $s.Rate=[int]$env:KIKI_TTS_RATE };"
    "$t=[IO.File]::ReadAllText($env:KIKI_TTS_FILE,[Text.Encoding]::UTF8);"
    "$s.Speak($t)"
)

_URL_RE = re.compile(r"https?://[^\s，。；：、）】》”’]+")
_CID_RE = re.compile(r"\[cid:[^\]]+\]", re.IGNORECASE)
_QUOTE_RE = re.compile(r"^(>|—{2,}|-{3,}|_{3,}|在.{0,30}写道[:：]?$|On .{0,60}wrote:?$)", re.IGNORECASE)


def clean_text(text: str, limit: int = 6000) -> str:
    """朗读前清洗：去掉引用块、URL、cid: 图片占位，长邮件截断到 limit 字。"""
    lines: list[str] = []
    for raw in (text or "").splitlines():
        one = raw.strip()
        if not one or _QUOTE_RE.match(one):
            continue
        lines.append(one)
    out = "，".join(lines)
    out = _URL_RE.sub(" ", out)
    out = _CID_RE.sub(" ", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    if limit > 0 and len(out) > limit:
        out = out[:limit] + "……后面还有内容，先读到这里。"
    return out


def speak_text(subject: str, sender: str, body: str) -> str:
    """拼出真正要念的东西：先报主题和发件人，再念正文。"""
    body = clean_text(body)
    head = []
    if (subject or "").strip():
        head.append("主题：" + subject.strip())
    if (sender or "").strip():
        head.append("来自：" + sender.strip())
    parts = head + ([body] if body else ["这封邮件没有可朗读的正文。"])
    return "。".join(parts)


def _write_temp(text: str) -> str:
    fd, path = tempfile.mkstemp(prefix="kikimail_tts_", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text or "")
    return path


def speak(text: str, rate: int = 0):
    """起一个后台朗读进程，返回 (进程, 临时文件路径)；调用方负责 stop()。"""
    path = _write_temp(text)
    env = dict(os.environ)
    env["KIKI_TTS_FILE"] = path
    env["KIKI_TTS_RATE"] = str(int(rate or 0))
    proc = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _PS],
        env=env,
        creationflags=_CREATE_NO_WINDOW,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return proc, path


def stop(proc, path: str = "") -> None:
    """停止朗读：杀掉进程，删掉临时 txt。"""
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
    if path:
        try:
            os.remove(path)
        except OSError:
            pass
