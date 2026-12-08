# -*- coding: utf-8 -*-
"""JDrop · 局域网传输助手 LAN Core（对外门面）

V4.13.3 起本文件只做**再导出**，实现已按职责拆分到两个包：

    core/
        constants.py   常量、应用元信息、路径、策略、主题模式
        jsonstore.py   JSON 原子写、路径锁、上传互斥锁
        config.py      配置加载/保存
        util.py        网卡探测、大小格式化、摘要、时间、崩溃日志、DPI
        identity.py    设备身份（DPAPI / 指纹 / TOFU / 提示音 / 回收站）
        discovery.py   设备发现（UDP 广播 + 心跳）
        quota.py       配额与在途预留
        grants.py      授权 / 申请 / 网页分享
        tasks.py       任务状态机与节流持久化
        fs.py          路径安全、拖放解析、目录扫描
        messages.py    消息存储
        runtime.py     资源路径、AUMID、安装清单、IPC
        base.py        上述基础层的聚合再导出

    net/
        files.py       临时文件命名、续传偏移、暂停登记、孤儿清扫、零拷贝推流
        server.py      HTTP 服务：路由、上传接收、预检、暂停、HTTP 客户端
        sender.py      发送引擎与撤回

设计约束（tests/qt_arch_check.py 会校验）：
- 本包不得 import 任何 GUI 框架（Qt 与 Tcl 系一律禁止）；
- 外部代码继续 `import lan_core` 即可，**无需修改调用点**；
- 新代码请直接 `from core.tasks import TaskManager`，不要再往门面里加实现。

署名：小囧同学
"""
import sys
from pathlib import Path

# 资源模块（user_data / network_tools / file_categories 等）位于 src/ 根，
# 子包下沉一级后必须显式把 src/ 放回搜索路径。
_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

# 按依赖顺序导入：被依赖的在前，避免循环引用。
from core.constants import *      # noqa: F401,F403,E402
from core.changelog import *      # noqa: F401,F403,E402
from core.jsonstore import *      # noqa: F401,F403,E402
from core.config import *         # noqa: F401,F403,E402
from core.util import *           # noqa: F401,F403,E402
from core.identity import *       # noqa: F401,F403,E402
from core.discovery import *      # noqa: F401,F403,E402
from core.quota import *          # noqa: F401,F403,E402
from core.grants import *         # noqa: F401,F403,E402
from core.tasks import *          # noqa: F401,F403,E402
from core.fs import *             # noqa: F401,F403,E402
from core.messages import *       # noqa: F401,F403,E402
from core.runtime import *        # noqa: F401,F403,E402
from net.files import *           # noqa: F401,F403,E402
from net.sender import *          # noqa: F401,F403,E402
from net.server import *          # noqa: F401,F403,E402

# 让 `lan_core.core.xxx` / `lan_core.net.xxx` 这类访问也能工作
import core                       # noqa: E402,F401
import net                        # noqa: E402,F401

__all__ = [k for k in list(globals()) if not k.startswith("__")]
