"""分类分流：把一段条款判定送达约定的办理入口，并保证同一次判定只留一条候选。

风险评估、人工复核和分流待办三个模块在这里一起写入，避免出现判定已记下、
但候选或待办只写了一半的情况。
"""
from __future__ import annotations

import hashlib
from typing import Any

from app.model import classify
from app.store import store

DEFAULT_THRESHOLD = 0.6
THRESHOLD_KEY = "review_threshold"

# 分流类型 -> (办理入口, 接收模块)
ROUTES: dict[str, tuple[str, str]] = {
    "未知": ("风险评估", "risk_result"),
    "低风险": ("风险评估", "risk_result"),
    "临界风险": ("人工复核", "review"),
}


def review_threshold() -> float:
    raw = store.get_setting(THRESHOLD_KEY, str(DEFAULT_THRESHOLD))
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_THRESHOLD


def set_review_threshold(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("阈值必须是 0 到 1 之间的数字") from exc
    if number < 0 or number > 1:
        raise ValueError("阈值必须是 0 到 1 之间的数字")
    store.set_setting(THRESHOLD_KEY, str(round(number, 3)))
    return review_threshold()


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def judgment_signature(条款编号: Any, text: Any) -> str:
    payload = f"{_text(条款编号)}|{_text(text)}"
    return "SIG-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def hit_summary(matches: list[dict[str, Any]]) -> str:
    return "、".join(f"{item['category']}×{item['hits']}" for item in matches)


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _find_assessment(评估编号: str) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows("risk_result") if row.get("评估编号") == 评估编号),
        None,
    )


def _number(row: dict[str, Any], *fields: str) -> float:
    for field in fields:
        if row.get(field) is not None:
            try:
                return float(row[field])
            except (TypeError, ValueError):
                continue
    return 0.0


def confidence_of(row: dict[str, Any]) -> float:
    return _number(row, "置信度", "置信度值")


def assessment_needs_review(row: dict[str, Any], threshold: float | None = None) -> bool:
    threshold = review_threshold() if threshold is None else threshold
    if row.get("风险等级") == "未知":
        return False  # 未知由风险评估办理，不再叠加人工复核
    return confidence_of(row) < threshold


def _review_reason(assessment: dict[str, Any], threshold: float) -> str:
    return (
        f"临界风险：{assessment.get('命中分类') or '多类命中'}，"
        f"置信度 {assessment.get('置信度', 0)} 低于阈值 {threshold}"
    )


def _ensure_assessment(
    *,
    条款编号: Any,
    text: str,
    负责人: str,
    result: dict[str, Any],
    signature: str,
    来源: str,
) -> dict[str, Any]:
    rows = store.rows("risk_result")
    row = next((item for item in rows if item.get("判定签名") == signature), None)
    if row is None:
        new_id = _next_id(rows)
        row = {
            "id": new_id,
            "评估编号": f"RS-{new_id:04d}",
            "条款编号": _text(条款编号),
            "条款原文": text,
            "判定签名": signature,
            "负责人": 负责人,
            "附注": "",
        }
        rows.append(row)
    row.update(
        {
            "风险等级": result["category"],
            "置信度": result["confidence"],
            "置信度值": result["confidence"],
            "命中分类": hit_summary(result["matches"]),
            "条款原文": text,
            "判定签名": signature,
            "来源": 来源,
        }
    )
    if not row.get("负责人"):
        row["负责人"] = 负责人
    if row.get("status") in (None, "已撤回"):
        row["status"] = "待确认"
        row["pending"] = True
    row["abnormal"] = result["confidence"] < 0.5
    return row


def _ensure_triage(
    *,
    assessment: dict[str, Any],
    kind: str,
    confidence: float,
    负责人: str,
    来源: str,
) -> dict[str, Any]:
    rows = store.rows("triage")
    source = assessment.get("评估编号")
    # 同一条评估同时只保留一条可办理待办；分流类型变化时旧待办随之失效。
    for item in rows:
        if (
            item.get("来源评估") == source
            and item.get("分流类型") != kind
            and item.get("status") in ("待办理", "办理中")
        ):
            item["status"] = "已失效"
            item["pending"] = False
            item["失效原因"] = f"分流类型已调整为{kind}"
    existing = next(
        (
            item
            for item in rows
            if item.get("来源评估") == source
            and item.get("分流类型") == kind
        ),
        None,
    )
    if existing is not None:
        existing["置信度"] = confidence
        existing["命中分类"] = assessment.get("命中分类", "")
        existing["办理入口"] = ROUTES[kind][0]
        if existing.get("status") == "已失效":
            existing["status"] = "待办理"
            existing["pending"] = True
            existing.pop("失效原因", None)
        return existing
    entry = {
        "id": _next_id(rows),
        "待办编号": f"TRI-{_next_id(rows):04d}",
        "条款编号": assessment.get("条款编号", ""),
        "来源评估": source,
        "判定签名": assessment.get("判定签名", ""),
        "分流类型": kind,
        "置信度": confidence,
        "命中分类": assessment.get("命中分类", ""),
        "办理入口": ROUTES[kind][0],
        "来源": 来源,
        "负责人": 负责人,
        "附注": "",
        "status": "待办理",
        "pending": True,
        "abnormal": False,
    }
    rows.append(entry)
    return entry


def _new_review_candidate(
    *,
    assessment: dict[str, Any],
    confidence: float,
    threshold: float,
    负责人: str,
    来源: str,
) -> dict[str, Any]:
    rows = store.rows("review")
    entry = {
        "id": _next_id(rows),
        "复核编号": f"REV-{_next_id(rows):04d}",
        "来源评估": assessment.get("评估编号", ""),
        "来源条款": assessment.get("条款编号", ""),
        "判定签名": assessment.get("判定签名", ""),
        "原评估结果": assessment.get("风险等级", ""),
        "原风险等级": assessment.get("风险等级", ""),
        "模型置信度": confidence,
        "命中分类": assessment.get("命中分类", ""),
        "触发原因": _review_reason(assessment, threshold),
        "触发阈值": threshold,
        "人工等级": "",
        "人工意见": "",
        "复核意见": "",
        "最终结论": "",
        "来源": 来源,
        "负责人": 负责人,
        "附注": "",
        "status": "待复核",
        "pending": True,
        "abnormal": True,
    }
    rows.append(entry)
    return entry


def _refresh_review_candidate(
    entry: dict[str, Any],
    *,
    assessment: dict[str, Any],
    confidence: float,
    threshold: float,
) -> None:
    entry.update(
        {
            "原评估结果": assessment.get("风险等级", ""),
            "原风险等级": assessment.get("风险等级", ""),
            "模型置信度": confidence,
            "命中分类": assessment.get("命中分类", ""),
            "判定签名": assessment.get("判定签名", ""),
            "触发原因": _review_reason(assessment, threshold),
            "触发阈值": threshold,
        }
    )


def _ensure_review(
    *,
    assessment: dict[str, Any],
    confidence: float,
    threshold: float,
    负责人: str,
    来源: str,
) -> tuple[dict[str, Any] | None, bool]:
    """保证同一条评估在当前阈值下只有一条可办理复核候选。

    同一阈值下重复送审只刷新同一条候选；阈值调整后重新评估会生成新的复核编号，
    旧候选标记失效，保留来源链路供追溯。
    """
    rows = store.rows("review")
    source = assessment.get("评估编号")
    if any(item.get("来源评估") == source and item.get("status") == "已复核" for item in rows):
        # 已有人工结论：重新评估不得生成新的待办候选覆盖生效意见。
        return next(
            row for row in rows
            if row.get("来源评估") == source and row.get("status") == "已复核"
        ), False

    pending = next(
        (
            item
            for item in rows
            if item.get("来源评估") == source and item.get("status") == "待复核"
        ),
        None,
    )
    if pending is not None and pending.get("触发阈值") == threshold:
        _refresh_review_candidate(
            pending, assessment=assessment, confidence=confidence, threshold=threshold
        )
        return pending, False

    for item in rows:
        if item.get("来源评估") != source or item.get("status") != "待复核":
            continue
        item["status"] = "已失效"
        item["pending"] = False
        item["abnormal"] = False
        item["失效原因"] = f"转人工阈值已调整为 {threshold}，复核候选重新生成"

    dormant = next(
        (
            item
            for item in rows
            if item.get("来源评估") == source
            and item.get("status") == "已失效"
            and item.get("触发阈值") == threshold
        ),
        None,
    )
    if dormant is not None:
        dormant["status"] = "待复核"
        dormant["pending"] = True
        dormant["abnormal"] = True
        dormant.pop("失效原因", None)
        _refresh_review_candidate(
            dormant, assessment=assessment, confidence=confidence, threshold=threshold
        )
        return dormant, False

    return _new_review_candidate(
        assessment=assessment,
        confidence=confidence,
        threshold=threshold,
        负责人=负责人,
        来源=来源,
    ), True


def _deactivate_review(assessment: dict[str, Any], reason: str) -> dict[str, Any] | None:
    rows = store.rows("review")
    existing = next(
        (
            item
            for item in rows
            if item.get("来源评估") == assessment.get("评估编号")
            and item.get("status") == "待复核"
        ),
        None,
    )
    if existing is not None:
        existing["status"] = "已失效"
        existing["pending"] = False
        existing["abnormal"] = False
        existing["失效原因"] = reason
    return existing


def dispatch(
    *,
    条款编号: Any,
    条款内容: Any,
    负责人: str = "",
    来源: str = "条款抽取",
) -> dict[str, Any]:
    """评估一段条款并把未知、低风险或临界风险写入对应的办理入口。"""
    text = _text(条款内容)
    result = classify(text)
    signature = judgment_signature(条款编号, text)
    threshold = review_threshold()
    assessment = _ensure_assessment(
        条款编号=条款编号,
        text=text,
        负责人=负责人,
        result=result,
        signature=signature,
        来源=来源,
    )
    category = result["category"]
    confidence = result["confidence"]

    if category == "未知":
        _deactivate_review(assessment, "判定为未知，转风险评估办理")
        triage = _ensure_triage(
            assessment=assessment,
            kind="未知",
            confidence=confidence,
            负责人=负责人,
            来源=来源,
        )
    elif confidence < threshold:
        _ensure_review(
            assessment=assessment,
            confidence=confidence,
            threshold=threshold,
            负责人=负责人,
            来源=来源,
        )
        triage = _ensure_triage(
            assessment=assessment,
            kind="临界风险",
            confidence=confidence,
            负责人=负责人,
            来源=来源,
        )
    else:
        if category == "低":
            _deactivate_review(assessment, "当前阈值下判定为低风险，转风险评估办理")
        else:
            _deactivate_review(assessment, "当前阈值下无需人工复核")
        triage = (
            _ensure_triage(
                assessment=assessment,
                kind="低风险",
                confidence=confidence,
                负责人=负责人,
                来源=来源,
            )
            if category == "低"
            else None
        )
    return {"assessment": assessment, "triage": triage, "result": result}


def reassess(assessment: dict[str, Any], *, 来源: str = "重新评估") -> dict[str, Any]:
    """按当前阈值重跑同一条评估，沿用原评估编号与判定签名。"""
    if not _text(assessment.get("条款原文")):
        return {
            "assessment": None,
            "triage": None,
            "result": {
                "category": assessment.get("风险等级", "未知"),
                "confidence": confidence_of(assessment),
                "matches": [],
            },
            "message": "缺少条款原文，未重新评估",
        }
    outcome = dispatch(
        条款编号=assessment.get("条款编号", ""),
        条款内容=assessment.get("条款原文", ""),
        负责人=assessment.get("负责人", ""),
        来源=来源,
    )
    outcome["message"] = f"评估 {assessment.get('评估编号')} 已按当前阈值重新评估"
    return outcome


def reassess_all(*, 来源: str = "重新评估") -> list[dict[str, Any]]:
    return [reassess(row, 来源=来源) for row in store.rows("risk_result")]


def _apply_confirmation(entry: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    payload = payload or {}
    人工等级 = str(
        payload.get("人工等级") or payload.get("等级") or entry.get("原风险等级") or ""
    )
    人工意见 = str(payload.get("人工意见") or payload.get("remark") or "").strip()
    if not 人工意见:
        人工意见 = "复核人确认模型原等级"
    entry["人工等级"] = 人工等级
    entry["人工意见"] = 人工意见
    entry["复核意见"] = 人工意见
    entry["最终结论"] = f"{人工等级}（人工复核）"
    entry["status"] = "已复核"
    entry["pending"] = False
    entry["abnormal"] = False
    entry.pop("失效原因", None)
    assessment = _find_assessment(str(entry.get("来源评估", "")))
    if assessment is not None:
        # 人工结论回写到评估；原始等级与模型置信度保持不动，便于逐条核对。
        assessment["复核状态"] = "已复核"
        assessment["复核编号"] = entry.get("复核编号")
        assessment["人工等级"] = 人工等级
        assessment["人工意见"] = 人工意见
    return entry


def _valid_pending(entry: dict[str, Any], assessment: dict[str, Any], threshold: float) -> dict[str, Any] | None:
    return next(
        (
            row
            for row in store.rows("review")
            if row.get("来源评估") == entry.get("来源评估")
            and row.get("id") != entry.get("id")
            and row.get("status") == "待复核"
            and assessment_needs_review(assessment, threshold)
        ),
        None,
    )


def confirm_review(entry: dict[str, Any], payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """校验复核候选在“复核开始后”是否仍然有效，并落到人工意见。"""
    if entry.get("status") == "已复核":
        return None, f"复核记录 {entry.get('复核编号')} 已复核，无需重复确认"
    if entry.get("status") == "已撤回":
        return None, f"复核记录 {entry.get('复核编号')} 已撤回，无法确认"
    assessment = _find_assessment(str(entry.get("来源评估", "")))
    if assessment is None:
        return None, "复核候选缺少来源评估，请重新领取对应记录"

    threshold = review_threshold()
    if entry.get("status") == "待复核" and assessment_needs_review(assessment, threshold):
        return _apply_confirmation(entry, payload), ""

    # 复核开始后阈值被调高：先接续同一来源下仍然有效的候选。
    replacement = _valid_pending(entry, assessment, threshold)
    if replacement is not None:
        previously_todo = entry.get("status") == "待复核"
        if previously_todo:
            entry["status"] = "已失效"
            entry["pending"] = False
            entry["abnormal"] = False
        entry["失效原因"] = f"已接续有效候选 {replacement.get('复核编号')}"
        _apply_confirmation(replacement, payload)
        return replacement, f"已接续有效候选 {replacement.get('复核编号')} 并完成复核确认"

    if assessment_needs_review(assessment, threshold):
        # 该来源仍应复核但没有可接续候选：同一条记录重新领取为待复核。
        entry["status"] = "待复核"
        entry["pending"] = True
        entry["abnormal"] = True
        entry["触发阈值"] = threshold
        entry.pop("失效原因", None)
        _refresh_review_candidate(
            entry, assessment=assessment,
            confidence=confidence_of(assessment), threshold=threshold,
        )
        return entry, f"复核记录 {entry.get('复核编号')} 已按当前阈值重新领取为待复核，请再次确认"

    entry["status"] = "已失效"
    entry["pending"] = False
    entry["abnormal"] = False
    entry["失效原因"] = "当前阈值下该项无需人工复核"
    return None, f"复核候选已失效：当前阈值下无需人工复核，记录 {entry.get('复核编号')} 已关闭"


def trace_review(entry: dict[str, Any]) -> dict[str, Any]:
    """返回复核记录的来源链路：原始等级、模型置信度与生效的人工意见。"""
    assessment = _find_assessment(str(entry.get("来源评估", "")))
    return {
        "复核编号": entry.get("复核编号"),
        "来源评估": entry.get("来源评估"),
        "来源条款": entry.get("来源条款") or (assessment or {}).get("条款编号", ""),
        "原始等级": entry.get("原风险等级") or entry.get("原评估结果"),
        "模型置信度": entry.get("模型置信度"),
        "命中分类": entry.get("命中分类"),
        "人工等级": entry.get("人工等级"),
        "生效的人工意见": entry.get("人工意见") or entry.get("复核意见"),
        "最终结论": entry.get("最终结论"),
        "状态": entry.get("status"),
        "评估现状": None if assessment is None else {
            "评估编号": assessment.get("评估编号"),
            "风险等级": assessment.get("风险等级"),
            "置信度": confidence_of(assessment),
            "复核状态": assessment.get("复核状态"),
        },
    }
