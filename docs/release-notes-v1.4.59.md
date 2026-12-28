# 奇奇邮 KikiMail 1.4.59（2026-12-28）

## Windows 安装包瘦身：175.6 MB → 134.9 MB

体积不是程序本身的问题，是 Qt WebEngine（Chromium 内核）被打包时把一堆运行时根本不会读的东西也收进来了。这次在 `build.ps1` 里加了一步自动裁剪：

| 剔掉的内容 | 大小 |
|---|---|
| `*.debug.pak`（Chromium 符号资源，只有调试器用） | 74.8 MB |
| `qtwebengine_devtools_resources.pak`（开发者工具前端） | 11.1 MB |
| `v8_context_snapshot.debug.bin` | 2.3 MB |
| `translations` 里 180 多个语种（只留中文） | 49.1 MB |
| `qtwebengine_locales` 里 60 多种界面语言（只留 zh-CN / zh-TW / en-US / en-GB） | 43.0 MB |

解压后目录 457.3 MB → **320.1 MB**，压缩包 175.6 MB → **134.9 MB**，功能一点没减。

另加了 `-DropSoftwareGL` 开关：再剔掉 `opengl32sw.dll`（19.7 MB 的软件 OpenGL 兜底，只有显卡驱动缺失的虚拟机 / 远程桌面才会用到），默认保留，怕老机器起不来。

内核本身没法再小：`Qt6WebEngineCore.dll` 一个文件就 194.9 MB，这是 Chromium 的量级；要真正轻只能换系统自带内核（Edge WebView2），那就等于把正文渲染整块重写，暂不做。

## 验证

- 瘦身包实际启动：窗口标题「奇奇邮 KikiMail 1.4.58」正常显示，WebEngine 内核数据文件（`icudtl.dat`、`qtwebengine_resources.pak`、语言包、v8 快照）齐全。
- Windows 自检 651 项 0 失败；安卓协议层自测 150 项 0 失败。

版本 `1.4.59`，Windows 安装包 `KikiMail-1.4.59-win64.zip`（134.9 MB），安卓 `KikiMail-1.4.59.apk`。
