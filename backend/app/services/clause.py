"""条款抽取领域服务：条款登记后立即走分类分流，判定结果写入约定的办理入口。"""
from __future__ import annotations

from app import routing
from app.services.base import BaseModuleService
from app.store import store


class ClauseService(BaseModuleService):
    MODULE = "clause"
    ENTITY = "条款"
    OPERATION_TERM = "条款确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["条款编号", "条款内容", "条款分类", "关联合同", "负责人", "附注"]
    REQUIRED_FIELDS = ["条款编号", "条款内容", "条款分类"]
    ACTIONS_TOUCH = ("risk_result", "review", "triage")
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"条款确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def after_create(self, entry):
        # 登记即分流：同一次判定重复送审时由判定签名命中同一条候选。
        outcome = routing.dispatch(
            条款编号=entry.get("条款编号", ""),
            条款内容=entry.get("条款内容", ""),
            负责人=entry.get("负责人", ""),
            来源="条款抽取",
        )
        assessment = outcome.get("assessment")
        if assessment:
            entry["评估编号"] = assessment.get("评估编号", "")
            entry["分流结果"] = assessment.get("风险等级", "")
