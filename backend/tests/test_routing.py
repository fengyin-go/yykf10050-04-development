"""分类分流与人工复核的业务测试。"""
from __future__ import annotations

import pytest

from app import routing
from app.services import SERVICES
from app.services.base import BaseModuleService
from app.store import store


@pytest.fixture(autouse=True)
def clean_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_DB", str(tmp_path / "workbench.sqlite3"))
    store.__init__()
    routing.set_review_threshold(routing.DEFAULT_THRESHOLD)


def clause_service():
    return SERVICES["clause"]


def create_clause(number: str, text: str):
    service = clause_service()
    entry, missing = service.create_entry(
        {"条款编号": number, "条款内容": text, "条款分类": "测试"}
    )
    assert entry is not None and not missing
    return entry


def assessments_by_signature(signature: str):
    return [row for row in store.rows("risk_result") if row.get("判定签名") == signature]


def reviews_for(评估编号: str):
    return [row for row in store.rows("review") if row.get("来源评估") == 评估编号]


def triage_for(评估编号: str):
    return [row for row in store.rows("triage") if row.get("来源评估") == 评估编号]


def test_unknown_and_low_route_to_risk_assessment():
    low = create_clause("L-1", "仅作通知与送达之用")
    unknown = create_clause("U-1", "本段没有可识别的风险字样")

    assert low["分流结果"] == "低"
    assert unknown["分流结果"] == "未知"

    low_todo = triage_for(low["评估编号"])
    unknown_todo = triage_for(unknown["评估编号"])
    assert [item["分流类型"] for item in low_todo] == ["低风险"]
    assert low_todo[0]["办理入口"] == "风险评估"
    assert [item["分流类型"] for item in unknown_todo] == ["未知"]
    assert unknown_todo[0]["办理入口"] == "风险评估"
    # 未知与低风险各自一条，不被合并
    assert len({item["待办编号"] for item in low_todo + unknown_todo}) == 2
    assert not reviews_for(low["评估编号"])
    assert not reviews_for(unknown["评估编号"])


def test_multiple_category_clause_is_critical_and_single_candidate():
    text = "任何一方违约须赔偿损失，并可调整赔偿金额"
    entry = create_clause("C-1", text)
    assert entry["分流结果"] == "高"

    signature = routing.judgment_signature("C-1", text)
    assessment = assessments_by_signature(signature)
    assert len(assessment) == 1
    assert assessment[0]["置信度"] == 0.5
    assert "高×1" in assessment[0]["命中分类"]
    assert "中×1" in assessment[0]["命中分类"]

    reviews = reviews_for(entry["评估编号"])
    assert len(reviews) == 1
    assert reviews[0]["原风险等级"] == "高"
    assert reviews[0]["模型置信度"] == 0.5
    assert reviews[0]["status"] == "待复核"

    todo = triage_for(entry["评估编号"])
    assert [item["分流类型"] for item in todo] == ["临界风险"]
    assert todo[0]["办理入口"] == "人工复核"
    assert todo[0]["待办编号"]


def test_resubmitting_same_judgment_keeps_single_candidate():
    text = "任何一方违约须赔偿损失，并可调整赔偿金额"
    first = create_clause("C-2", text)
    second = create_clause("C-2", text)

    assert second["评估编号"] == first["评估编号"]
    signature = routing.judgment_signature("C-2", text)
    assert len(assessments_by_signature(signature)) == 1
    assert len(reviews_for(first["评估编号"])) == 1
    assert len(triage_for(first["评估编号"])) == 1


def test_threshold_raise_reassess_creates_new_candidate_and_retires_old():
    text = "任何一方违约须赔偿损失，并可调整赔偿金额"
    entry = create_clause("C-3", text)
    source = entry["评估编号"]
    old_review = reviews_for(source)[0]

    routing.set_review_threshold(0.9)
    assessment = next(
        row for row in store.rows("risk_result") if row["评估编号"] == source
    )
    with store.transaction("risk_result", "review", "triage"):
        routing.reassess(assessment)

    reviews = reviews_for(source)
    pending = [row for row in reviews if row["status"] == "待复核"]
    assert len(pending) == 1
    assert pending[0]["触发阈值"] == 0.9
    retired = next(row for row in reviews if row["复核编号"] == old_review["复核编号"])
    assert retired["status"] == "已失效"
    assert retired["失效原因"].startswith("转人工阈值已调整为")

    service = SERVICES["review"]
    result, message = service.run_action(old_review["id"], "复核确认", {"remark": "旧候选"})
    # 旧候选已失效，但同来源有新的有效候选：接续到新候选完成复核。
    assert result is not None
    assert result["复核编号"] == pending[0]["复核编号"]
    assert "接续" in message
    assert result["status"] == "已复核"


def test_review_confirmation_records_versioned_trace():
    text = "任何一方违约须赔偿损失，并可调整赔偿金额"
    entry = create_clause("C-4", text)
    source = entry["评估编号"]
    review = reviews_for(source)[0]
    service = SERVICES["review"]

    result, _ = service.run_action(
        review["id"], "复核确认",
        {"人工等级": "中", "人工意见": "赔偿叠加调整，人工定为中风险"},
    )
    assert result is not None
    assert result["status"] == "已复核"
    assert result["人工等级"] == "中"

    trace = service.get_entry(review["id"])["复核链路"]
    assert trace["原始等级"] == "高"
    assert trace["模型置信度"] == 0.5
    assert trace["人工等级"] == "中"
    assert trace["生效的人工意见"] == "赔偿叠加调整，人工定为中风险"

    # 已复核候选不因重新评估被重置
    with store.transaction("risk_result", "review", "triage"):
        routing.reassess(
            next(row for row in store.rows("risk_result") if row["评估编号"] == source)
        )
    assert len(reviews_for(source)) == 1
    assert reviews_for(source)[0]["status"] == "已复核"

    repeated, message = service.run_action(review["id"], "复核确认", {"remark": "重复"})
    assert repeated is None
    assert "已复核" in message


def test_risk_assessment_confirmation_accepts_model_level():
    text = "本段没有可识别的风险字样"
    entry = create_clause("U-2", text)
    source = entry["评估编号"]
    service = SERVICES["risk_result"]
    assessment = next(row for row in store.rows("risk_result") if row["评估编号"] == source)

    result, _ = service.run_action(assessment["id"], "评估确认", {"remark": "未知项已人工判读"})
    assert result is not None
    assert result["status"] == "已确认"

    trace_entry = next(
        row for row in store.rows("triage") if row.get("来源评估") == source
    )
    assert trace_entry["status"] == "已办理"


def test_transaction_rolls_back_partial_routing():
    class FailingTriage(BaseModuleService):
        MODULE = "triage"
        ENTITY = "分流待办"
        STATUS_ORDER = ["待办理"]
        ACTION_RULES = {"领取办理": "办理中"}

    service = FailingTriage()
    before = len(store.rows("triage"))
    with pytest.raises(RuntimeError):
        with store.edit("triage"):
            store.rows("triage").append({"id": 999, "待办编号": "TRI-TMP", "status": "待办理"})
            raise RuntimeError("boom")
    assert len(store.rows("triage")) == before
