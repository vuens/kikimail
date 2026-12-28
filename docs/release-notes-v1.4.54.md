# KikiMail 1.4.54（20261228f）

修「输入框里的字显示不全」：占位提示被上下边框切掉半行、长提示被右边缘直接砍断。

## 输入框留出足够的内空

原来只给了 `padding: 6px 9px`，高度全靠字体撑：一旦系统把字号放大（辅助功能里的「文本大小」）、或者高 DPI 下字体被替换，内容区就被压到 20px 以内，占位提示的上下笔画直接被切掉。现在统一改成 `padding: 5px 9px` + `min-height: 24px`，输入框高度 32 → 36px，文字居中、上下都留白；多行文本框（`QPlainTextEdit` / `QTextEdit`）不设最小高度，高度仍由各自布局决定。

## 占位提示看得清、也不再被砍断

- 占位提示原来是 Qt 默认的 50% 透明灰，暗色主题下几乎看不见；现在跟随主题取「次级文字色」（`QPalette.PlaceholderText`），明亮 / 暗黑都够清楚，又不抢正式内容。
- 太长的几条占位文案缩短了，避免在右边缘被半个字砍断：
  - 密码框：`应用密码 / 密码（已保存过就留空不改）` → `应用密码 / 密码（留空不改）`，已保存过显示 `已保存（留空不改）`；详细说明移到 tooltip。
  - VirusTotal key：`可选：virustotal.com 免费申请后填这里，用来判恶意/钓鱼` → `可选：virustotal.com 免费申请（判恶意/钓鱼）`。
  - BOCE key：`可选：boce.com 的 key，只看是否被墙 / 备案黑名单` → `可选：boce.com 的 key（只看被墙/备案）`。

## 验证

- 自检 598 项 0 失败。
- 冒烟全部通过（新增：输入框样式里有 `min-height`、垂直 padding 不再是 6px、`QPalette.PlaceholderText` 等于当前主题的次级文字色）。
- 量到的实际值：四个输入框 `height = sizeHint = 36`（圆角边框 1 + padding 5 + 内容 24 + padding 5 + 边框 1）。
- 截图按 1.4.54 重出（`windows-webdav.png` / `windows-preferences.png` 等）。
- 目录版 1.4.54 已部署 `D:\Green_Softs\KikiMail`，实跑标题 `奇奇邮 KikiMail 1.4.54`。
- git 双端仍按用户要求暂停，等通知。
