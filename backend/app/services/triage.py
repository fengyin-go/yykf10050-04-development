"""分流待办领域服务：每条分流判定只有一条可办理候选记录。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class TriageService(BaseModuleService):
    MODULE = "triage"
    ENTITY = "分流待办"
    OPERATION_TERM = "领取办理"
    ACTION_HOLD = None
    LIST_FIELDS = ["待办编号", "条款编号", "来源评估", "分流类型", "置信度", "命中分类", "办理入口", "来源", "负责人", "附注"]
    REQUIRED_FIELDS = ["待办编号", "条款编号", "分流类型"]
    STATUS_ORDER = ["待办理", "办理中", "已办理", "已归档"]
    ACTION_RULES = {"领取办理": "办理中", "办理完成": "已办理", "归档记录": "已归档"}
    NEGATIVE_ACTIONS = ["归档记录"]

    def _run_action(self, entry_id: int, action: str, payload: dict[str, Any] | None = None):
        if action in ("领取办理", "办理完成"):
            entry = store.find(self.MODULE, entry_id)
            if entry is not None and entry.get("status") == "已失效":
                return None, f"待办 {entry.get('待办编号')} 已失效：{entry.get('失效原因', '来源已变更')}"
        return super()._run_action(entry_id, action, payload or {})

