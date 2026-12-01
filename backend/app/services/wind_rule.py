"""短跑风速规则领域服务：维护顺风风速上限的版本化规则。

午间补报等场景可以登记新版本上限（如 2.0 调整为 1.8），确认后生效；
纪录奖定案时快照当时的适用上限，后续规则调整不追溯已颁发的奖项。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 短跑项目默认顺风风速上限（m/s）：无已确认规则时兜底使用。
DEFAULT_WIND_LIMIT = 2.0
DEFAULT_SCOPE = "短跑项目（通用）"


class WindRuleService(BaseModuleService):
    MODULE = "wind_rule"
    ENTITY = "风速规则"
    OPERATION_TERM = "确认规则"
    ACTION_HOLD = None
    LIST_FIELDS = ["适用范围", "风速上限", "生效状态", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["风速上限"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认规则": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        values["适用范围"] = (values.get("适用范围") or "").strip() or DEFAULT_SCOPE
        limit_raw = (values.get("风速上限") or "").strip()
        try:
            float(limit_raw)
        except ValueError:
            return f"风速上限「{limit_raw}」不是有效数字"
        return None

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action == "确认规则":
            try:
                float(str(entry.get("风速上限") or "").strip())
            except ValueError:
                return f"风速上限「{entry.get('风速上限')}」不是有效数字，无法确认"
        return None

    @classmethod
    def current_limit(cls) -> float:
        """返回当前适用的风速上限：取最新一条已确认规则，缺失时回退默认值 2.0。"""
        rows = [
            row for row in store.cross_read("wind_rule")
            if row.get("status") == "已确认" and str(row.get("风速上限") or "").strip()
        ]
        if not rows:
            return DEFAULT_WIND_LIMIT
        latest = max(rows, key=lambda row: int(row.get("id", 0)))
        try:
            return float(str(latest["风速上限"]).strip())
        except ValueError:
            return DEFAULT_WIND_LIMIT
