"""人工复核领域服务：复核候选来自分流判定，确认时校验来源评估仍然有效。"""
from __future__ import annotations

from typing import Any

from app.routing import confirm_review, trace_review
from app.services.base import BaseModuleService
from app.store import store


class ReviewService(BaseModuleService):
    MODULE = "review"
    ENTITY = "人工复核"
    OPERATION_TERM = "复核确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "复核编号", "来源评估", "来源条款", "原评估结果", "模型置信度",
        "命中分类", "触发原因", "人工等级", "人工意见", "最终结论", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["复核编号", "原评估结果", "复核意见"]
    ACTIONS_TOUCH = ("risk_result",)
    STATUS_ORDER = ["待复核", "已复核", "已失效", "已撤回"]
    ACTION_RULES = {"复核确认": "已复核", "提交确认": "待复核", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        result = dict(entry)
        result["复核链路"] = trace_review(entry)
        return result

    def _run_action(self, entry_id: int, action: str, payload: dict[str, Any] | None = None):
        payload = payload or {}
        if action == "复核确认":
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            target, message = confirm_review(entry, payload)
            if target is None:
                return None, message
            return target, message or f"{self.ENTITY}已{action}"
        if action == "提交确认":
            entry = store.find(self.MODULE, entry_id)
            if entry is not None and entry.get("status") == "已失效":
                return None, f"复核记录 {entry.get('复核编号')} 已失效：{entry.get('失效原因', '来源已变更')}"
        return super()._run_action(entry_id, action, payload)
