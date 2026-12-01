"""短跑纪录资格核定规则：根据同场次同成绩的正式风速回执判定纪录资格。

规则要点：
- 只承认可以归到同一场次和同一次成绩、且已确认的风速回执（正式/后补均需先确认）；
- 风速小于或等于当次适用上限时具备纪录资格，等于上限仍可参加纪录核定；
- 超过上限只取消纪录资格，不影响名次与普通名次奖；
- 回执缺失时不直接否决，而是保留补件，等待正式风速回执补报。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.store import store
from app.services.wind_rule import WindRuleService

SPRINT_KEYWORDS = ("100米", "200米", "短跑", "跨栏", "接力")


def is_sprint_event(event_name: str) -> bool:
    name = (event_name or "").strip()
    return any(keyword in name for keyword in SPRINT_KEYWORDS)


def find_event_score(event_name: str, participant: str) -> dict[str, Any] | None:
    """查找选手在指定赛项（场次）下的最优已确认短跑成绩（用时最短）。"""
    candidates = [
        s for s in store.cross_read("score_entry")
        if s.get("status") == "已确认"
        and (s.get("对应场次") or "").strip() == (event_name or "").strip()
        and (s.get("参赛方") or "").strip() == (participant or "").strip()
    ]
    if not candidates:
        return None

    def _time(score: dict[str, Any]) -> float:
        try:
            return float(str(score.get("得分", "inf")).strip() or "inf")
        except ValueError:
            return float("inf")

    return min(candidates, key=_time)


def receipts_for_score(score: dict[str, Any]) -> list[dict[str, Any]]:
    """返回可归到同一场次和同一次成绩的已确认正式风速回执。"""
    event_name = (score.get("对应场次") or "").strip()
    score_refs = {
        (score.get("登记编号") or "").strip(),
        f"{(score.get('参赛方') or '').strip()}{(score.get('得分') or '').strip()}",
        (score.get("参赛方") or "").strip(),
    }
    score_refs.discard("")
    return [
        r for r in store.cross_read("wind_receipt")
        if r.get("status") == "已确认"
        and (r.get("关联场次") or "").strip() == event_name
        and (r.get("关联成绩") or "").strip() in score_refs
    ]


@dataclass
class EligibilityDecision:
    eligible: bool | None  # True=具备资格；False=超上限退回；None=回执缺失，保留补件
    event_name: str
    participant: str
    score_value: str | None
    wind_value: float | None
    wind_limit: float
    receipt_type: str | None
    receipt_id: int | None
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "eligible": self.eligible,
            "event_name": self.event_name,
            "participant": self.participant,
            "score_value": self.score_value,
            "wind_value": self.wind_value,
            "wind_limit": self.wind_limit,
            "receipt_type": self.receipt_type,
            "receipt_id": self.receipt_id,
            "reason": self.reason,
        }


def evaluate_record_eligibility(event_name: str, participant: str) -> EligibilityDecision:
    """按当前数据对某选手某短跑赛项的纪录资格进行核定。"""
    event_name = (event_name or "").strip()
    participant = (participant or "").strip()
    limit = WindRuleService.current_limit()

    score = find_event_score(event_name, participant)
    if score is None:
        return EligibilityDecision(
            eligible=None, event_name=event_name, participant=participant,
            score_value=None, wind_value=None, wind_limit=limit,
            receipt_type=None, receipt_id=None,
            reason=f"赛项「{event_name}」缺少参赛方「{participant}」的已确认成绩，无法核定纪录资格",
        )

    receipts = receipts_for_score(score)
    if not receipts:
        return EligibilityDecision(
            eligible=None, event_name=event_name, participant=participant,
            score_value=(score.get("得分") or "").strip(),
            wind_value=None, wind_limit=limit,
            receipt_type=None, receipt_id=None,
            reason="缺少可归到同一场次和同一次成绩的正式风速回执，保留补件后再核定纪录奖",
        )

    # 同次成绩存在多份回执时，以最新确认的一份为准（后补回执可覆盖原回执口径）。
    receipt = max(receipts, key=lambda r: int(r.get("id", 0)))
    wind_value = float(str(receipt.get("风速读数") or "0").strip())
    # 含等号：风速等于适用上限时仍可参加纪录核定；超过上限只影响纪录资格。
    eligible = wind_value <= limit
    if eligible:
        reason = (
            f"风速 {wind_value:g} m/s 未超过适用上限 {limit:g} m/s"
            f"（{receipt.get('回执类型', '正式')}回执 {receipt.get('id')}），具备纪录资格"
        )
    else:
        reason = (
            f"风速 {wind_value:g} m/s 超过适用上限 {limit:g} m/s"
            f"（{receipt.get('回执类型', '正式')}回执 {receipt.get('id')}），"
            "仅取消纪录资格，名次与名次奖不受影响"
        )
    return EligibilityDecision(
        eligible=eligible, event_name=event_name, participant=participant,
        score_value=(score.get("得分") or "").strip(),
        wind_value=wind_value, wind_limit=limit,
        receipt_type=receipt.get("回执类型"), receipt_id=receipt.get("id"),
        reason=reason,
    )
