"""正文阅读器：用 Qt WebEngine（Chromium）渲染邮件 HTML。

Qt 自带的富文本引擎（QTextBrowser）不认 flex、媒体查询、`display:none` 的隐藏层，
也不认嵌套布局表，营销邮件进去必然错位：隐藏的 preheader 被顶出来、文字被挤成
每行几个字母、远程图片只显示碎图标。Chromium 是原样解析，排版跟网页版一致。

安全口径没变：脚本一律不执行、插件关掉；远程图片默认由拦截器掐断，点「显示图片」
之后才放行，再重新渲染一遍。
"""

from __future__ import annotations

from html import escape as html_escape

from PyQt6.QtCore import QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import QVBoxLayout, QWidget

from .. import darkmail


def wrap_web(html: str, palette: dict, mixed: bool = False) -> str:
    """给 Chromium 的正文套一层样式。

    亮色主题什么都不改，邮件什么颜色就什么颜色。

    暗色主题**不再整页反色**：反色会把品牌黄反成橄榄绿、黑卡片反成灰白、按钮底色变脏，
    看着又花又不清楚。现在改成「去掉邮件写死的浅色底 + 文字统一成阅读色 + 图片不调色」，
    处理细节在 `kikimail.darkmail`，这里只负责把样式和它拼起来。

    `mixed=True` 表示传进来的 HTML 里除了邮件正文还有程序自己画的部分（聚合页的
    发件人条、详情卡、折叠行），那些已经用主题色画好了，不能再被当成邮件正文处理。
    """
    bg = palette.get("reader_bg") or palette["panel"]
    # 聚合页的行、详情卡、分隔线全是程序自己拿 table width=100% 画的，不给左右留白就会
    # 从最左边贴到最右边；单封邮件的正文本身多有自己的边距，保持原样不动。
    pad = "6px 20px 22px 20px" if mixed else "0"
    css = f"""
    <style>
      html {{ background: {bg}; }}
      html, body {{ margin: 0; padding: 0; }}
      body {{ font-size: 14px; line-height: 1.6;
              color: {palette['text']}; background: {bg}; }}
      #km-mail {{ background: {bg}; padding: {pad}; }}
      img {{ max-width: 100%; height: auto; }}
      table {{ max-width: 100%; }}
      pre {{ white-space: pre-wrap; }}
      hr {{ border: 0; border-top: 1px solid {palette['border']}; margin: 12px 0; }}
    </style>
    """
    if palette.get("name") == "dark":
        css += darkmail.dark_css(palette)
        if not mixed:
            html = darkmail.darken_html(html, palette)
    return css + f'<div id="km-mail">{html}</div>'

try:  # 打包时没带 WebEngine 也能活：主窗口会退回 QTextBrowser
    from PyQt6.QtWebEngineCore import (
        QWebEnginePage, QWebEngineProfile, QWebEngineSettings,
        QWebEngineUrlRequestInterceptor,
    )
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    HAVE_WEBENGINE = True
except Exception:  # pragma: no cover - 只在没装 WebEngine 的环境走到
    HAVE_WEBENGINE = False


if HAVE_WEBENGINE:

    class _Blocker(QWebEngineUrlRequestInterceptor):
        """拦外网请求：`block_remote` 为真时，一切 http/https 资源都不许出去。"""

        def __init__(self, parent=None):
            super().__init__(parent)
            self.block_remote = True

        def interceptRequest(self, info):  # noqa: N802 - Qt 接口
            if not self.block_remote:
                return
            if info.requestUrl().scheme().lower() in ("http", "https"):
                info.block(True)

    class _MailPage(QWebEnginePage):
        def __init__(self, profile, reader):
            super().__init__(profile, reader)
            self.reader = reader

        def acceptNavigationRequest(self, url, nav_type, is_main_frame):  # noqa: N802
            kind = QWebEnginePage.NavigationType
            if nav_type == kind.NavigationTypeLinkClicked:
                text = url.toString()
                if text.startswith("km-"):
                    self.reader.internal_link.emit(text)
                    return False
                QDesktopServices.openUrl(url)
                return False
            return is_main_frame

    class WebMailReader(QWidget):
        """和 `widgets.MailReader` 同一套用法，只是真的排版。"""

        internal_link = pyqtSignal(str)

        def __init__(self, palette: dict, parent=None):
            super().__init__(parent)
            self.p = palette
            self.allow_remote = False
            # None = 正文配色跟主题走；True = 强制浅色正文；False = 强制暗色正文
            # （就是网易邮箱大师那个「读信正文浅色模式」，只动正文、不动界面）
            self.body_light = None
            self._last = None  # (row, html, text, translation, lang)
            self._last_mixed = False

            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)

            self.profile = QWebEngineProfile(self)
            self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
            self.profile.setPersistentCookiesPolicy(
                QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
            self.blocker = _Blocker(self.profile)
            self.profile.setUrlRequestInterceptor(self.blocker)

            self.view = QWebEngineView(self)
            self.page_ = _MailPage(self.profile, self)
            self.view.setPage(self.page_)
            st = self.view.settings()
            off = QWebEngineSettings.WebAttribute
            for attr in ("JavascriptEnabled", "JavascriptCanOpenWindows", "PluginsEnabled",
                         "LocalContentCanAccessRemoteUrls", "AllowRunningInsecureContent",
                         "WebGLEnabled", "PdfViewerEnabled", "FullScreenSupportEnabled"):
                if hasattr(off, attr):
                    try:
                        st.setAttribute(getattr(off, attr), False)
                    except Exception:
                        pass
            try:
                st.setAttribute(off.LocalContentCanAccessFileUrls, True)
            except Exception:
                pass
            self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
            lay.addWidget(self.view)

            self.apply_palette(palette)

        # -------------------------------------------------- 和 MailReader 对齐的接口
        def apply_palette(self, palette: dict):
            self.p = palette
            self.page_.setBackgroundColor(QColor(palette.get("reader_bg") or palette["panel"]))
            if self._last:
                row, html, text, tr, lang = self._last
                self.show_mail(row, html, text, translation=tr, translation_lang=lang,
                               mixed=self._last_mixed)

        def body_palette(self) -> dict:
            """正文用哪套配色：默认跟主题，开了「正文亮色/暗色」就强制另一套。"""
            if self.body_light is None:
                return self.p
            from . import theme as _theme

            return _theme.resolve("light" if self.body_light else "dark", "classic")

        def show_mail(self, row: dict | None, body_html: str = "", body_text: str = "",
                      loading: bool = False, translation: str = "", translation_lang: str = "",
                      mixed: bool = False):
            self._last = (row, body_html, body_text, translation, translation_lang)
            self._last_mixed = bool(mixed)
            if row is None:
                self._render(self._notice("选择左侧邮件开始阅读"))
                return
            if loading:
                self._render(self._notice("正在下载正文…"))
                return
            bp = self.body_palette()
            dark_body = (bp.get("name") or "") == "dark"
            head = self._translation_panel(translation, translation_lang) if translation else ""
            # 翻译面板是程序按主题画的，只有正文交给 darkmail 改色；改完再拼到面板后面
            if body_html and body_html.strip():
                body = body_html if (mixed or not dark_body) else darkmail.darken_html(body_html, bp)
                html = head + wrap_web(body, bp, mixed=True)
            elif body_text:
                plain = f"<div style='white-space:pre-wrap;'>{html_escape(body_text)}</div>"
                body = darkmail.darken_html(plain, bp) if dark_body else plain
                html = head + wrap_web(body, bp, mixed=True)
            elif head:
                html = head
            else:
                html = self._notice("（这封邮件没有可显示的正文）")
            self._render(html)

        def current_html(self) -> str:
            """最近一次交给渲染的邮件 HTML（自检 / 冒烟用）。"""
            return self._last[1] if self._last else ""

        def print_to(self, printer) -> bool:
            """打印当前正文（Chromium 排版），成功返回 True。"""
            try:
                self.page_.print(printer, lambda ok: None)
                return True
            except Exception:
                return False

        # -------------------------------------------------- 内部
        def _render(self, html: str):
            self.blocker.block_remote = not self.allow_remote
            bp = self.body_palette()
            # 整页底色跟着正文配色走：强制亮色时是白底，否则用主题的阅读底色
            self.page_.setBackgroundColor(
                QColor(bp.get("reader_bg") or bp["panel"]))
            if not self.allow_remote:
                # 占位框跟着正文配色走，别在暗色下糊一块浅灰
                html = html.replace(
                    "</style>",
                    f"img{{min-width:6px;min-height:6px;background:{bp['panel_alt']};"
                    f"border:1px dashed {bp['border_strong']};box-sizing:border-box}}</style>", 1)
            data = html.encode("utf-8")
            if len(data) > 1_800_000:
                # setHtml 有 2MB 限制，大邮件改用 setContent
                self.view.setContent(data, "text/html; charset=utf-8", QUrl("about:blank"))
            else:
                self.view.setHtml(html, QUrl("about:blank"))

        def _notice(self, text: str) -> str:
            return (
                "<html><body style='margin:0;background:transparent;'>"
                f"<div style='color:{self.p['text_sub']};font-family:system-ui;"
                f"font-size:13px;text-align:center;margin-top:60px;'>{html_escape(text)}</div>"
                "</body></html>"
            )

        def _translation_panel(self, text: str, lang: str = "") -> str:
            label = f"译文 · {lang}" if lang else "译文"
            body = html_escape(text).replace("\n", "<br>")
            return (
                f"<div style='border-left:3px solid {self.p['accent']}; background:{self.p['hover']};"
                f"padding:10px 14px; margin:2px 0 16px 0; border-radius:4px;'>"
                f"<div style='color:{self.p['text_sub']}; font-size:12px; margin-bottom:6px;'>{label}</div>"
                f"<div style='font-size:14px; line-height:1.75;'>{body}</div></div>"
                f"<div style='color:{self.p['text_sub']}; font-size:12px; margin:0 0 6px 0;'>原文</div>"
            )

else:  # pragma: no cover
    class WebMailReader:  # type: ignore[no-redef]
        internal_link = None

        def __init__(self, *a, **k):
            raise RuntimeError("这台机器没装 Qt WebEngine")
