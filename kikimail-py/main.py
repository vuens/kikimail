"""KikiMail 启动脚本：双击/命令行运行，也是 PyInstaller 的打包入口。

    python main.py               正常启动
    python main.py --demo        用演示数据启动
"""

import sys

from kikimail.app import main

if __name__ == "__main__":
    sys.exit(main())
