"""风险评估领域服务：分流判定写入评估候选，确认时接受模型原等级或人工改判。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class RiskResultService(BaseModuleService):
    MODULE = "risk_result"
    ENTITY = "风险评估"
    OPERATION_TERM = "评估确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "评估编号", "条款编号", "条款原文", "风险等级", "置信度",
        "命中分类", "判定签名", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["评估编号", "条款编号", "风险等级"]
    EXTRA_FIELDS = ["置信度值", "条款原文", "判定签名", "来源"]
    ACTIONS_TOUCH = ("review", "triage")
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"评估确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def before_store(self, entry: dict[str, Any]) -> None:
        # 登记时兼容旧字段名 置信度值，两个字段始终同源。
        if entry.get("置信度") is None and entry.get("置信度值") is not None:
            entry["置信度"] = entry["置信度值"]
        if entry.get("置信度值") is None and entry.get("置信度") is not None:
            entry["置信度值"] = entry["置信度"]

    def after_action(self, entry: dict[str, Any], action: str, payload: dict[str, Any] | None = None) -> None:
        if action == "评估确认":
            self._accept_model_result(entry, payload or {})
        elif action == "撤回记录":
            self._retire_candidates(entry, "来源评估已撤回")

    def _accept_model_result(self, entry: dict[str, Any], payload: dict[str, Any]) -> None:
        """从风险评估确认已复核结果：复核记录写明人工采纳了哪个模型等级。"""
        self.mark_reviewed(entry, payload)
        self.settle_triage(entry, "风险评估确认")

    def mark_reviewed(self, entry: dict[str, Any], payload: dict[str, Any] | None = None) -> None:
        payload = payload or {}
        for row in store.rows("review"):
            if row.get("来源评估") != entry.get("评估编号"):
                continue
            if row.get("status") == "已复核":
                # 已复核的人工意见优先：后续评估确认不得覆盖生效意见。
                entry.setdefault("人工等级", row.get("人工等级"))
                entry.setdefault("人工意见", row.get("人工意见"))
                entry["复核状态"] = "已复核"
                continue
            row["人工等级"] = str(payload.get("人工等级") or entry.get("风险等级", ""))
            row["人工意见"] = str(
                payload.get("人工意见") or payload.get("remark") or "风险评估确认模型原等级"
            )
            row["复核意见"] = row["人工意见"]
            row["最终结论"] = f"{row['人工等级']}（风险评估确认）"
            row["status"] = "已复核"
            row["pending"] = False
            row["abnormal"] = False
            row["确认入口"] = "风险评估"
            entry["复核状态"] = "已复核"
            entry["人工等级"] = row["人工等级"]
            entry["人工意见"] = row["人工意见"]
        entry.setdefault("复核状态", "未复核")

    def settle_triage(self, entry: dict[str, Any], reason: str) -> None:
        for row in store.rows("triage"):
            if row.get("来源评估") == entry.get("评估编号") and row.get("status") in ("待办理", "办理中"):
                row["status"] = "已办理"
                row["pending"] = False
                row["办理说明"] = reason

    def _retire_candidates(self, entry: dict[str, Any], reason: str) -> None:
        for row in store.rows("review"):
            if row.get("来源评估") == entry.get("评估编号") and row.get("status") == "待复核":
                row["status"] = "已失效"
                row["pending"] = False
                row["失效原因"] = reason
        self.settle_triage(entry, reason)

