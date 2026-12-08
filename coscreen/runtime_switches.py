"""让保存不随文献库变慢的几项改动各自的开关。

每个开关在模块首次导入时读一次环境变量 ``REVIEWFLOW_<名称>``，值为 ``off``
才关闭，其余一律开启。``REVIEWFLOW_FAST_PATHS=off`` 一次关掉全部开关，每个
请求都走改动之前的路径。
"""
from __future__ import annotations

import os

_MASTER = "REVIEWFLOW_FAST_PATHS"


def _switch(name: str) -> bool:
    if os.environ.get(_MASTER, "").strip().lower() == "off":
        return False
    return os.environ.get(f"REVIEWFLOW_{name}", "").strip().lower() != "off"


#: 筛选类请求内共用数据库连接（coscreen.request_connections）。
SHARED_CONNECTIONS = _switch("SHARED_CONNECTIONS")
#: 建表自检、账本安装、超长键迁移每个库文件只做一次（coscreen.db.init_db）。
LIBRARY_CHECK_ONCE = _switch("LIBRARY_CHECK_ONCE")
#: 进度只在决定表上数，总数按目录版本记住（coscreen.db.get_progress）。
PROGRESS_FROM_DECISIONS = _switch("PROGRESS_FROM_DECISIONS")
