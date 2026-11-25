"""进程实例 id（F6：启动自愈归属）。

2026-11-25 从 ``engine.py`` 拆出：``recovery.py`` 与 ``engine.py`` 都要用它，
放在独立模块避免二者循环 import。

语义代价（V3.9 全量检修 F6-a 对抗审查裁决）：未设 ``NOVELOS_INSTANCE_ID`` 时，
实例 id 每次进程启动重新生成，「上一次的自己」崩溃留下的带旧 instance_id 的
RUNNING run **不在**启动自愈范围（跨实例防护的必然结果）——用
``python scripts/db_maintenance.py fix --apply`` 清理；需要重启自愈能力的部署
（如常驻服务）应显式设置 ``NOVELOS_INSTANCE_ID`` 固定身份。
"""

from __future__ import annotations

import os
from uuid import uuid4

_PROCESS_INSTANCE_ID = os.environ.get("NOVELOS_INSTANCE_ID") or uuid4().hex
"""本服务进程的实例 id（模块导入时生成一次）。

来源：``NOVELOS_INSTANCE_ID`` 环境变量（显式固定跨重启身份）；未设置时退回 uuid4 hex
（每次进程启动重新生成）。

用途：写 ``workflow_runs.instance_id`` + 限定 ``recover_interrupted_runs`` 的收尾范围。
「实例」= 一个服务进程（引擎本身无状态，API 层每请求新建引擎）；同进程内所有引擎
共享该 id，跨进程互不相同——这是「B 启动不误杀 A 在跑的 run」的判据。
"""


def current_instance_id() -> str:
    """返回本进程实例 id（``main.py`` lifespan 启动自愈 / 引擎写 run 行共用）。"""
    return _PROCESS_INSTANCE_ID


__all__ = ["current_instance_id", "_PROCESS_INSTANCE_ID"]
