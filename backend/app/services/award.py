"""奖项设置领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

纪录奖在确认（颁发）时必须通过短跑纪录资格核定：
- 风速不超过当次适用上限（含等号）才能确认，并快照定案时的风速与上限；
- 超过上限则退回纪录奖，名次奖照常颁发；
- 缺少正式风速回执时不否决，保留补件，纪录奖维持待处理状态。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.services.record_eligibility import (
    evaluate_record_eligibility,
    is_sprint_event,
)
from app.store import store


class AwardService(BaseModuleService):
    MODULE = "award"
    ENTITY = "奖项"
    OPERATION_TERM = "确认奖项"
    ACTION_HOLD = None
    LIST_FIELDS = ["奖项名称", "奖项类型", "奖励类别", "颁发对象", "颁奖顺序", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["奖项名称", "奖励类别", "颁发对象"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认奖项": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    RECORD_KEYWORD = "纪录"

    def _is_record_award(self, entry: dict[str, Any]) -> bool:
        award_type = (entry.get("奖项类型") or "").strip()
        if award_type:
            return award_type == "纪录奖"
        return self.RECORD_KEYWORD in str(entry.get("奖项名称") or "")

    def _resolve_event_name(self, participant: str) -> str | None:
        # 优先从选手的已确认成绩回溯其参赛赛项（同一场次）。
        for row in store.cross_read("score_entry"):
            if (row.get("参赛方") or "").strip() == participant and row.get("status") == "已确认":
                return (row.get("对应场次") or "").strip()
        return None

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action != "确认奖项" or not self._is_record_award(entry):
            return None

        participant = (entry.get("颁发对象") or "").strip()
        if participant in ("", "待定", "待评选"):
            return "纪录奖颁发对象尚未确定，无法核定纪录资格"

        event_name = self._resolve_event_name(participant)
        if not event_name:
            return f"参赛方「{participant}」暂无已确认成绩，无法核定纪录资格"
        if not is_sprint_event(event_name):
            # 非短跑项目不适用风速规则，按普通流程颁发。
            return None

        decision = evaluate_record_eligibility(event_name, participant)
        entry["eligibility"] = decision.as_dict()

        if decision.eligible is None:
            # 回执缺失：保留下一步需要的补件，纪录奖维持现状不颁发。
            entry["record_pending_documents"] = [
                f"赛项「{event_name}」参赛方「{participant}」的正式风速回执"
            ]
            entry["pending"] = True
            return decision.reason
        if decision.eligible is False:
            # 超过上限：退回纪录奖；名次奖不受影响、照常颁发。
            entry["record_rejected"] = True
            entry["record_reject_reason"] = decision.reason
            entry["pending"] = True
            return f"纪录奖退回：{decision.reason}"
        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        """纪录奖确认成功后，快照定案时实际适用的风速与上限。"""
        if action != "确认奖项" or not self._is_record_award(entry):
            return
        decision_data = entry.get("eligibility")
        if not isinstance(decision_data, dict) or decision_data.get("eligible") is not True:
            return
        # 已颁发的纪录奖可凭快照还原定案时的风速和适用上限，后续规则调整不追溯。
        entry["record_decision_snapshot"] = {
            "event_name": decision_data.get("event_name"),
            "participant": decision_data.get("participant"),
            "score_value": decision_data.get("score_value"),
            "wind_value": decision_data.get("wind_value"),
            "wind_limit": decision_data.get("wind_limit"),
            "receipt_id": decision_data.get("receipt_id"),
            "receipt_type": decision_data.get("receipt_type"),
            "decided_on": date.today().isoformat(),
        }
        entry.pop("record_pending_documents", None)
        entry.pop("record_rejected", None)
        entry.pop("record_reject_reason", None)
