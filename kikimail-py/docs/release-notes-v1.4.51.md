# KikiMail 1.4.51（20261228c）

这一版只改打包方式和随之而来的下载说明，功能与 1.4.50 一致。

## 改成目录版（onedir）

- 从这版起 Windows 包是**一个文件夹**：`KikiMail-1.4.51-win64\`，里面 `KikiMail.exe` + `_internal\`（Chromium 内核、Qt 库、Python 运行时都在里面），压缩包解开就是一整个目录，双击 exe 即用。
- 实测启动：冷启动（新文件首次被杀软扫一遍）约 14 秒，之后每次 **2.5 秒**左右进主界面；上一版单文件 exe 每次都要先把 170MB 内核解压到临时目录，稳定在 **19.7 秒**。
- 体积：解压后 457 MB，压缩包 175.5 MB（原来单文件 exe 170 MB，压缩后差不多，多出来的是不再重复压缩内核）。
- `build.ps1` 默认 `--onedir`；需要单文件 exe 时加 `-OneFile` 开关。zip 里带一层同名文件夹，用户解压出来就是一个完整程序目录。
- 部署到固定目录时要点：`KikiMail.exe` 与 `_internal` 必须同目录，替换前先退出程序（运行中 `_internal` 里的 dll 被占用无法覆盖）。数据仍在 `%LOCALAPPDATA%\KikiMail`，与程序目录无关，换目录不会丢邮件。

## 下载说明（README）

- 「下载」段和「Windows 版 / 直接用」段改成目录版口径：解压得到文件夹、双击里面的 exe、exe 不能单独拷走、要挪位置就整体挪。
- 构建命令说明同步为「自检 → PyInstaller 目录版 → release\KikiMail-<版本>-win64.zip」。

## 验证

- 自检 558 项 0 失败；部署版实跑标题 `奇奇邮 KikiMail 1.4.51`，`QtWebEngineProcess` 正常拉起，正文仍按 Chromium 原版式渲染。
- 目录版冷/热启动计时脚本跑两轮：13.74s / 2.53s。
- `docs\screenshots\*.png` 全部按 1.4.51 重出（标题栏版本号一致）。
- git 双端仍按用户要求暂停，只做了本地产物与部署。
