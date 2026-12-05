"""本地文本分类模型"""
from typing import Any

RISK_KW = {
    "高": ["违约金", "解除权", "赔偿", "单方终止", "不可撤销", "连带责任", "无条件"],
    "中": ["修改", "变更", "调整", "延期", "补充", "协商", "另行约定"],
    "低": ["确认", "通知", "送达", "备案", "登记", "附件"],
}
RANK = {"未知": 0, "低": 1, "中": 2, "高": 3}


def classify(text: str) -> dict[str, Any]:
    tl = text.lower()
    scores: dict[str, int] = {}
    for cat, words in RISK_KW.items():
        s = sum(1 for w in words if w.lower() in tl)
        if s > 0:
            scores[cat] = s
    if not scores:
        return {"category": "未知", "confidence": 0.0, "matches": []}
    t = sum(scores.values())
    b = max(scores, key=lambda c: (scores[c], RANK[c]))
    return {
        "category": b,
        "confidence": round(scores[b] / t, 3),
        # 按类别保存命中明细，条款命中多类时仍能说明来源。
        "matches": [{"category": c, "hits": scores[c]} for c in sorted(scores, key=lambda c: (-scores[c], -RANK[c]))],
    }


def should_review(c: float, t: float = 0.6) -> bool:
    return c < t
