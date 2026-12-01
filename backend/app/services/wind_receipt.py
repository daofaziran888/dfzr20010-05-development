"""风速回执领域服务：登记某次短跑成绩的正式/后补风速测量回执。

纪录资格只承认可以归到同一场次和同一次成绩、且已经确认的正式风速回执；
草稿或待确认的回执仍属补件，不能作为核定依据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class WindReceiptService(BaseModuleService):
    MODULE = "wind_receipt"
    ENTITY = "风速回执"
    OPERATION_TERM = "确认回执"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "关联场次", "关联成绩", "风速读数", "回执类型", "测量时间",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联场次", "关联成绩", "风速读数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认回执": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    RECEIPT_TYPES = ("正式", "后补")

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        values["回执类型"] = (values.get("回执类型") or "").strip() or "正式"
        if values["回执类型"] not in self.RECEIPT_TYPES:
            return f"回执类型「{values['回执类型']}」无效，仅支持：{'、'.join(self.RECEIPT_TYPES)}"

        wind_raw = (values.get("风速读数") or "").strip()
        try:
            float(wind_raw)
        except ValueError:
            return f"风速读数「{wind_raw}」不是有效数字"

        event_name, score = self._resolve_score(
            (values.get("关联场次") or "").strip(),
            (values.get("关联成绩") or "").strip(),
        )
        if score is None:
            return (
                f"关联成绩「{values.get('关联成绩')}」无法归到场次"
                f"「{values.get('关联场次')}」的已确认成绩，不能作为同次成绩的风速回执"
            )
        values["关联场次"] = event_name
        return None

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action == "确认回执":
            try:
                float(str(entry.get("风速读数") or "").strip())
            except ValueError:
                return f"风速读数「{entry.get('风速读数')}」不是有效数字，无法确认"
            _event_name, score = self._resolve_score(
                (entry.get("关联场次") or "").strip(),
                (entry.get("关联成绩") or "").strip(),
            )
            if score is None:
                return (
                    f"关联成绩「{entry.get('关联成绩')}」无法归到场次"
                    f"「{entry.get('关联场次')}」的已确认成绩，回执不能确认"
                )
        return None

    @staticmethod
    def _resolve_score(event_name: str, score_ref: str) -> tuple[str, dict[str, Any] | None]:
        """把回执上的场次/成绩引用解析为同一场次下的同一次已确认成绩。

        成绩引用可以是成绩记录的登记编号，或「参赛方+得分」组合；
        解析后返回规范化的场次（赛项）名称与成绩记录。
        """
        scores = store.cross_read("score_entry")
        candidates = [
            s for s in scores
            if s.get("status") == "已确认"
            and (s.get("对应场次") or "").strip() == event_name
        ]
        score = next(
            (s for s in candidates if (s.get("登记编号") or "").strip() == score_ref),
            None,
        )
        if score is None:
            score = next(
                (s for s in candidates
                 if f"{(s.get('参赛方') or '').strip()}{(s.get('得分') or '').strip()}" == score_ref),
                None,
            )
        if score is None:
            # 仅给出参赛方时，取该选手在本场次的最优（短跑用时最短）已确认成绩
            same_participant = [
                s for s in candidates if (s.get("参赛方") or "").strip() == score_ref
            ]
            if same_participant:
                score = min(
                    same_participant,
                    key=lambda s: float(str(s.get("得分", "inf")).strip() or "inf"),
                )
        if score is None:
            return event_name, None
        return (score.get("对应场次") or "").strip(), score
