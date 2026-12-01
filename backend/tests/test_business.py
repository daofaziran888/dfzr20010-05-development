"""业务逻辑测试：赛项→场次→成绩→排名链、场地/裁判冲突检测、申诉→成绩变更、运动员校验。"""
from __future__ import annotations

import importlib
import os
import sys
from unittest.mock import patch

import pytest


@pytest.fixture
def fresh_store(tmp_path):
    """为每个测试创建独立的临时数据库。"""
    db_path = str(tmp_path / "test.sqlite3")

    for key in list(sys.modules):
        if key.startswith("app.") or key == "app":
            del sys.modules[key]

    with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
        import app.store as mod_store
        mod_store.store = mod_store.Store()

        import app.services.base
        import app.services

        names = [
            "athlete", "award", "certificate", "contingency", "equipment",
            "legacy", "match_slot", "media_broadcast", "protest", "ranking",
            "referee", "score_entry", "sport_event", "summary", "team_roster",
            "timeline", "venue_plan", "volunteer", "wind_rule", "wind_receipt",
            "record_eligibility",
        ]
        for n in names:
            importlib.reload(importlib.import_module(f"app.services.{n}"))
        importlib.reload(importlib.import_module("app.services"))

        yield mod_store.store


class TestSportEventChain:

    def test_01_create_event_with_venue_check(self, fresh_store):
        from app.services.sport_event import SportEventService
        svc = SportEventService()

        entry, missing = svc.create_entry({
            "项目名称": "女子100米",
            "组别分类": "成年组",
            "场地需求": "不存在的场地",
        })
        assert entry is None
        assert "不存在的场地" in missing[0]

        entry, missing = svc.create_entry({
            "项目名称": "女子100米",
            "组别分类": "成年组",
            "场地需求": "主体育场",
        })
        assert entry is not None
        assert missing == []
        assert entry["项目名称"] == "女子100米"

    def test_02_register_event_invalid_referee_count(self, fresh_store):
        """测试 2：登记赛项时裁判人数格式无效。"""
        from app.services.sport_event import SportEventService
        svc = SportEventService()

        entry, missing = svc.create_entry({
            "项目名称": "男子200米",
            "组别分类": "成年组",
            "场地需求": "主体育场",
            "裁判人数": "零",
        })
        assert entry is None
        assert "不是有效数字" in missing[0]

        entry2, missing2 = svc.create_entry({
            "项目名称": "男子200米",
            "组别分类": "成年组",
            "场地需求": "主体育场",
            "裁判人数": "3",
        })
        assert entry2 is not None
        assert missing2 == []

    def test_03_match_slot_venue_conflict(self, fresh_store):
        """测试 3：场次编排 - 同场地同时段冲突检测。"""
        from app.services.match_slot import MatchSlotService
        from app.store import store

        # 先确认裁判：创建新裁判确保可执裁时段匹配
        with store.edit("referee"):
            referees = store.rows("referee")
            new_id = max((int(r.get("id", 0)) for r in referees), default=0) + 1
            referees.append({
                "id": new_id, "status": "已确认", "pending": False, "abnormal": False,
                "裁判姓名": "何裁判", "执裁项目": "男子100米",
                "资格等级": "国家级", "可执裁时段": "2026-09-05",
                "登记编号": f"REFE-{new_id:04d}", "负责人": "测试",
                "生效版本": "v1.0", "备注说明": "测试裁判",
            })

        svc = MatchSlotService()
        entry, _ = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-05",
            "对阵双方": "E组 vs F组",
            "场地名称": "主体育场",
            "裁判安排": "何裁判",
        })
        assert entry is not None
        result, msg = svc.run_action(entry["id"], "发布赛程")
        assert result is not None, msg
        assert result["status"] == "已确认"

        # 同一时段同一场地重复编排 - 应失败
        entry2, missing = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-05",
            "对阵双方": "G组 vs H组",
            "场地名称": "主体育场",
        })
        assert entry2 is None
        assert "已被场次" in missing[0]

    def test_04_match_slot_referee_conflict(self, fresh_store):
        """测试 4：场次编排 - 裁判同时段冲突检测。"""
        from app.services.match_slot import MatchSlotService
        svc = MatchSlotService()

        # 孙裁判可执裁时段 2026-09-02
        entry, _ = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-02",
            "对阵双方": "A组 vs B组",
            "场地名称": "主体育场",
            "裁判安排": "孙裁判",
        })
        assert entry is not None
        result, msg = svc.run_action(entry["id"], "发布赛程")
        assert result is not None, msg
        assert result["status"] == "已确认"

        entry2, _ = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-02",
            "对阵双方": "C组 vs D组",
            "场地名称": "田径场沙坑",
            "裁判安排": "孙裁判",
        })
        assert entry2 is not None
        result2, msg2 = svc.run_action(entry2["id"], "发布赛程")
        assert result2 is None
        assert "裁判冲突" in msg2

    def test_05_score_entry_triggers_ranking(self, fresh_store):
        """测试 5：成绩录入后自动触发排名重算。"""
        from app.services.match_slot import MatchSlotService
        from app.services.score_entry import ScoreEntryService
        from app.store import store

        match_svc = MatchSlotService()
        match, _ = match_svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-02",
            "对阵双方": "排名测试",
            "场地名称": "田径场沙坑",
            "裁判安排": "孙裁判",
        })
        assert match is not None
        mr, msg = match_svc.run_action(match["id"], "发布赛程")
        assert mr is not None, msg

        # 检查种子成绩
        rankings_before = store.cross_read("ranking")
        before_count = len([r for r in rankings_before
                            if (r.get("计算依据") or "").strip() == "男子100米"
                            and r.get("status") == "已确认"])

        score_svc = ScoreEntryService()
        s1, _ = score_svc.create_entry({
            "对应场次": "男子100米",
            "参赛方": "王飞人",
            "得分": "9.85",
        })
        assert s1 is not None
        r1, m1 = score_svc.run_action(s1["id"], "录入成绩")
        assert r1 is not None, m1

        s2, _ = score_svc.create_entry({
            "对应场次": "男子100米",
            "参赛方": "李快跑",
            "得分": "10.05",
        })
        assert s2 is not None
        r2, m2 = score_svc.run_action(s2["id"], "录入成绩")
        assert r2 is not None, m2

        # 验证排名已生成（新录入的两条有排名值）
        rankings = store.cross_read("ranking")
        rfe = [r for r in rankings
               if (r.get("计算依据") or "").strip() == "男子100米"
               and r.get("status") == "已确认"]
        assert len(rfe) >= 2, f"期望至少 2 条排名，实际 {len(rfe)} 条"
        # 验证每个排名记录有当前排名值
        for r in rfe:
            assert (r.get("当前排名") or "").strip() != ""
        # 验证 seed 排名和 new 排名存在
        assert any((rr.get("排名规则") or "").strip() == "王飞人" for rr in rfe)
        assert any((rr.get("排名规则") or "").strip() == "李快跑" for rr in rfe)
        # 新录入的两条应该有连续排名

    def test_06_athlete_team_roster_check(self, fresh_store):
        from app.services.athlete import AthleteService
        svc = AthleteService()

        entry, missing = svc.create_entry({
            "姓名": "张三",
            "所属队伍": "广州队",
            "参赛号码": "ATH-301",
            "报名项目": "男子100米",
        })
        assert entry is None
        assert "名册尚未审核" in missing[0]

        entry, missing = svc.create_entry({
            "姓名": "张三",
            "所属队伍": "北京队",
            "参赛号码": "ATH-301",
            "报名项目": "男子100米",
        })
        assert entry is not None
        assert missing == []

    def test_07_athlete_duplicate_bib(self, fresh_store):
        from app.services.athlete import AthleteService
        svc = AthleteService()

        entry, missing = svc.create_entry({
            "姓名": "李四",
            "所属队伍": "北京队",
            "参赛号码": "ATH-101",
            "报名项目": "男子100米",
        })
        assert entry is None
        assert "已被运动员" in missing[0]

    def test_08_athlete_event_not_confirmed(self, fresh_store):
        from app.services.athlete import AthleteService
        svc = AthleteService()

        entry, missing = svc.create_entry({
            "姓名": "王五",
            "所属队伍": "北京队",
            "参赛号码": "ATH-500",
            "报名项目": "男子铅球",
        })
        assert entry is None
        assert "尚未确认" in missing[0]

    def test_09_protest_freeze_scores(self, fresh_store):
        """测试 9：申诉成立后冻结成绩。创建时传入仲裁结果。"""
        from app.services.match_slot import MatchSlotService
        from app.services.protest import ProtestService
        from app.store import store

        ms = MatchSlotService()
        m, _ = ms.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-01",
            "对阵双方": "申诉测试组",
            "场地名称": "主体育场",
            "裁判安排": "周裁判",
        })
        assert m is not None
        mr, _ = ms.run_action(m["id"], "发布赛程")
        assert mr is not None

        svc = ProtestService()
        # 创建时直接传入仲裁结果，因为 LIST_FIELDS 包含"仲裁结果"
        entry, _ = svc.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "对手违例",
            "仲裁结果": "申诉成立，成绩无效",
        })
        assert entry is not None
        result, msg = svc.run_action(entry["id"], "仲裁申诉")
        assert result is not None, msg

        scores = store.cross_read("score_entry")
        frozen = [s for s in scores if s.get("frozen_by_protest") == str(entry["id"])]
        assert len(frozen) > 0
        for s in frozen:
            assert s["status"] == "已撤回"
            assert s["abnormal"] is True

    def test_10_protest_dismiss_unfreeze(self, fresh_store):
        """测试 10：申诉驳回后解冻成绩。创建时设置仲裁结果。"""
        from app.services.match_slot import MatchSlotService
        from app.services.protest import ProtestService
        from app.store import store

        ms = MatchSlotService()
        m, _ = ms.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-01",
            "对阵双方": "解冻测试组",
            "场地名称": "主体育场",
            "裁判安排": "周裁判",
        })
        assert m is not None
        mr, _ = ms.run_action(m["id"], "发布赛程")
        assert mr is not None

        svc = ProtestService()

        e1, _ = svc.create_entry({
            "申诉方": "上海队",
            "争议场次": "男子100米",
            "申诉理由": "计时器误差",
            "仲裁结果": "申诉成立，成绩无效",
        })
        assert e1 is not None
        svc.run_action(e1["id"], "仲裁申诉")

        e2, _ = svc.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "申诉复核",
            "仲裁结果": "申诉驳回，维持原判",
        })
        assert e2 is not None
        result, msg = svc.run_action(e2["id"], "仲裁申诉")
        assert result is not None, msg

        scores = store.cross_read("score_entry")
        frozen_by_2 = [s for s in scores if s.get("frozen_by_protest") == str(e2["id"])]
        assert len(frozen_by_2) == 0

    def test_11_referee_event_qualification_check(self, fresh_store):
        from app.services.referee import RefereeService
        svc = RefereeService()

        entry, missing = svc.create_entry({
            "裁判姓名": "刘裁判",
            "执裁项目": "男子100米",
            "资格等级": "国家级",
            "可执裁时段": "2026-09-01",
        })
        assert entry is not None
        assert missing == []

        entry2, missing2 = svc.create_entry({
            "裁判姓名": "马裁判",
            "执裁项目": "不存在的赛项",
            "资格等级": "一级",
        })
        assert entry2 is None
        assert "不存在" in missing2[0]

    def test_12_ranking_calculation_integration(self, fresh_store):
        from app.store import store
        result = store.recalculate_ranking(1)
        assert result["ok"] is True
        stats = result["data"]
        assert stats["event_name"] == "男子100米"
        rankings = stats["rankings"]
        if len(rankings) >= 2:
            assert rankings[0]["rank"] == 1
            assert rankings[1]["rank"] == 2

    def test_13_store_count_athletes_by_team(self, fresh_store):
        from app.store import store
        assert store.count_athletes_by_team(1) >= 2
        assert store.count_athletes_by_team(999) == 0

    def test_14_store_find_slots_by_time(self, fresh_store):
        from app.store import store
        assert len(store.find_slots_by_time(None, "2026-09-01")) >= 1
        assert store.find_slots_by_time(None, "") == []

    def test_15_store_get_scores_for_match(self, fresh_store):
        from app.store import store
        scores = store.get_scores_for_match(1)
        assert len(scores) >= 2
        for s in scores:
            assert s["status"] == "已确认"
            assert (s.get("对应场次") or "").strip() == "男子100米"

    def test_16_protest_affects_match_slot_status(self, fresh_store):
        """测试 16：申诉成立后对应场次状态废档。"""
        from app.services.match_slot import MatchSlotService
        from app.services.protest import ProtestService
        from app.store import store

        ms = MatchSlotService()
        match, _ = ms.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-01",
            "对阵双方": "决赛组",
            "场地名称": "主体育场",
            "裁判安排": "周裁判",
        })
        assert match is not None
        mr, msg = ms.run_action(match["id"], "发布赛程")
        assert mr is not None, msg
        assert mr["status"] == "已确认"

        ps = ProtestService()
        protest, _ = ps.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "裁判判罚争议",
            "仲裁结果": "申诉成立，改判重赛",
        })
        assert protest is not None
        ps.run_action(protest["id"], "仲裁申诉")

        # 从数据库重新读取场次状态
        slot = store.find("match_slot", match["id"])
        assert slot is not None
        assert slot.get("status") == "已撤回"
        assert slot.get("abnormal") is True


class TestWindRecordEligibility:
    """短跑风速上限、风速回执与纪录奖核定的端到端规则。"""

    def _publish_sprint_match(self):
        from app.services.match_slot import MatchSlotService
        svc = MatchSlotService()
        match, _ = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-02",
            "对阵双方": "风速核定组",
            "场地名称": "主体育场",
            "裁判安排": "孙裁判",
        })
        assert match is not None
        result, msg = svc.run_action(match["id"], "发布赛程")
        assert result is not None, msg
        return match

    def _confirm_score(self, score_value: str, reg_no: str) -> dict:
        from app.services.score_entry import ScoreEntryService
        svc = ScoreEntryService()
        entry, missing = svc.create_entry({
            "对应场次": "男子100米",
            "参赛方": "王飞人",
            "得分": score_value,
            "登记编号": reg_no,
        })
        assert entry is not None, missing
        result, msg = svc.run_action(entry["id"], "录入成绩")
        assert result is not None, msg
        return result

    def _record_award(self, name: str = "男子100米纪录奖", obj: str = "王飞人"):
        from app.services.award import AwardService
        svc = AwardService()
        entry, missing = svc.create_entry({
            "奖项名称": name,
            "奖项类型": "纪录奖",
            "奖励类别": "纪录奖",
            "颁发对象": obj,
        })
        assert entry is not None, missing
        return svc, entry

    def test_17_default_limit_is_2_0_and_rule_update_takes_effect(self, fresh_store):
        from app.services.wind_rule import WindRuleService
        assert WindRuleService.current_limit() == 2.0

        svc = WindRuleService()
        rule, missing = svc.create_entry({"风速上限": "1.8", "备注说明": "午间补报后调整"})
        assert rule is not None, missing
        # 草稿规则不生效
        assert WindRuleService.current_limit() == 2.0
        confirmed, msg = svc.run_action(rule["id"], "确认规则")
        assert confirmed is not None, msg
        assert WindRuleService.current_limit() == 1.8

    def test_18_missing_wind_receipt_holds_supplement_rank_award_unaffected(self, fresh_store):
        from app.services.award import AwardService
        from app.services.record_eligibility import evaluate_record_eligibility
        from app.store import store

        self._publish_sprint_match()
        score = self._confirm_score("9.81", "SCOR-981")
        assert score["status"] == "已确认"

        # 名次照常有效：王飞人在男子100米的排名记录保持已确认
        rankings = store.cross_read("ranking")
        wang_ranks = [
            r for r in rankings
            if (r.get("计算依据") or "").strip() == "男子100米"
            and (r.get("排名规则") or "").strip() == "王飞人"
        ]
        assert wang_ranks
        assert all(r.get("status") == "已确认" for r in wang_ranks)

        # 无回执：核定结论为保留补件
        decision = evaluate_record_eligibility("男子100米", "王飞人")
        assert decision.eligible is None
        assert decision.wind_limit == 2.0
        assert "风速回执" in decision.reason

        # 纪录奖确认被拦下，保留下一步需要的补件
        award_svc, award = self._record_award()
        result, msg = award_svc.run_action(award["id"], "确认奖项")
        assert result is None
        assert "风速回执" in msg
        stored = store.find("award", award["id"])
        assert stored["status"] != "已确认"
        assert stored["record_pending_documents"]
        assert stored["pending"] is True

        # 普通名次奖不看风速，照常颁发
        rank_svc = RankAwardHelper.create()
        rank_award, missing = rank_svc.create_entry({
            "奖项名称": "男子100米亚军",
            "奖项类型": "名次奖",
            "奖励类别": "银牌",
            "颁发对象": "李快跑",
        })
        assert rank_award is not None, missing
        confirmed, msg = rank_svc.run_action(rank_award["id"], "确认奖项")
        assert confirmed is not None, msg
        assert confirmed["status"] == "已确认"

    def test_19_late_receipt_wind_1_9_over_limit_1_8_rejects_record_award(self, fresh_store):
        from app.services.wind_receipt import WindReceiptService
        from app.services.wind_rule import WindRuleService
        from app.store import store

        self._publish_sprint_match()
        self._confirm_score("9.81", "SCOR-981")

        # 午间补报：上限由 2.0 改为 1.8
        rule_svc = WindRuleService()
        rule, _ = rule_svc.create_entry({"风速上限": "1.8", "备注说明": "午间补报调整"})
        rule_svc.run_action(rule["id"], "确认规则")
        assert WindRuleService.current_limit() == 1.8

        # 送入风速 1.9 的后补回执并确认
        receipt_svc = WindReceiptService()
        receipt, missing = receipt_svc.create_entry({
            "关联场次": "男子100米",
            "关联成绩": "SCOR-981",
            "风速读数": "1.9",
            "回执类型": "后补",
            "测量时间": "2026-09-02 12:30",
        })
        assert receipt is not None, missing
        confirmed_receipt, msg = receipt_svc.run_action(receipt["id"], "确认回执")
        assert confirmed_receipt is not None, msg

        # 确认此前受理的纪录奖：1.9 > 1.8，依据实际适用值退回
        award_svc, award = self._record_award()
        result, msg = award_svc.run_action(award["id"], "确认奖项")
        assert result is None
        assert "超过适用上限" in msg
        stored = store.find("award", award["id"])
        assert stored["status"] != "已确认"
        assert stored["record_rejected"] is True
        assert stored["eligibility"]["wind_value"] == 1.9
        assert stored["eligibility"]["wind_limit"] == 1.8

        # 普通名次仍然有效、名次奖照常颁发
        wang_ranks = [
            r for r in store.cross_read("ranking")
            if (r.get("计算依据") or "").strip() == "男子100米"
            and (r.get("排名规则") or "").strip() == "王飞人"
        ]
        assert wang_ranks
        assert all(r.get("status") == "已确认" for r in wang_ranks)
        rank_svc = RankAwardHelper.create()
        rank_award, _ = rank_svc.create_entry({
            "奖项名称": "男子100米冠军名次奖",
            "奖项类型": "名次奖",
            "奖励类别": "金牌",
            "颁发对象": "王飞人",
        })
        confirmed, msg = rank_svc.run_action(rank_award["id"], "确认奖项")
        assert confirmed is not None, msg
        assert confirmed["status"] == "已确认"

    def test_20_wind_equal_to_limit_eligible_and_snapshot_survives_rule_change(self, fresh_store):
        from app.services.wind_receipt import WindReceiptService
        from app.services.wind_rule import WindRuleService
        from app.store import store

        self._publish_sprint_match()
        self._confirm_score("9.81", "SCOR-981")

        rule_svc = WindRuleService()
        rule, _ = rule_svc.create_entry({"风速上限": "1.8"})
        rule_svc.run_action(rule["id"], "确认规则")

        # 再送一份风速恰为 1.8 的后补回执：等于上限仍可参加纪录核定
        receipt_svc = WindReceiptService()
        receipt, _ = receipt_svc.create_entry({
            "关联场次": "男子100米",
            "关联成绩": "王飞人9.81",
            "风速读数": "1.8",
            "回执类型": "后补",
        })
        ok, msg = receipt_svc.run_action(receipt["id"], "确认回执")
        assert ok is not None, msg

        award_svc, award = self._record_award()
        confirmed, msg = award_svc.run_action(award["id"], "确认奖项")
        assert confirmed is not None, msg
        assert confirmed["status"] == "已确认"
        snapshot = confirmed["record_decision_snapshot"]
        assert snapshot["wind_value"] == 1.8
        assert snapshot["wind_limit"] == 1.8
        assert snapshot["score_value"] == "9.81"

        # 之后上限改回 2.0：已颁发纪录奖仍可还原定案时的风速和适用上限
        new_rule, _ = rule_svc.create_entry({"风速上限": "2.0"})
        rule_svc.run_action(new_rule["id"], "确认规则")
        assert WindRuleService.current_limit() == 2.0
        stored = store.find("award", award["id"])
        assert stored["record_decision_snapshot"]["wind_limit"] == 1.8
        assert stored["record_decision_snapshot"]["wind_value"] == 1.8

    def test_21_receipt_must_match_same_event_and_same_score(self, fresh_store):
        from app.services.record_eligibility import evaluate_record_eligibility
        from app.services.wind_receipt import WindReceiptService

        self._publish_sprint_match()
        self._confirm_score("9.81", "SCOR-981")

        # 无法归到同一场次同一次成绩的回执不允许登记
        receipt_svc = WindReceiptService()
        bad, missing = receipt_svc.create_entry({
            "关联场次": "男子100米",
            "关联成绩": "SCOR-NOPE",
            "风速读数": "0.9",
        })
        assert bad is None
        assert "无法归到" in missing[0]

        # 未确认的回执不算正式风速回执，核定仍要求补件
        draft, missing = receipt_svc.create_entry({
            "关联场次": "男子100米",
            "关联成绩": "SCOR-981",
            "风速读数": "0.9",
        })
        assert draft is not None, missing
        decision = evaluate_record_eligibility("男子100米", "王飞人")
        assert decision.eligible is None

        ok, msg = receipt_svc.run_action(draft["id"], "确认回执")
        assert ok is not None, msg
        decision = evaluate_record_eligibility("男子100米", "王飞人")
        assert decision.eligible is True
        assert decision.wind_value == 0.9


class RankAwardHelper:
    """测试辅助：构造奖项服务。"""

    @staticmethod
    def create():
        from app.services.award import AwardService
        return AwardService()