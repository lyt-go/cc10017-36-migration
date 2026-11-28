"""时刻取证迁移与仪器标定凭据核验的领域规则测试。

覆盖业务约定：
1. 存量日期迁移保留日期精度，不虚构明确时刻，旧日期仍可查询；
2. 补报带时区时刻，反复导入只确认一次，跨时区不重复偏移；
3. 09:00 确认的凭据明确覆盖当天 17:00，14:00 待确认更正不顶替旧证；
4. 历史报告仪器关联可回查，新复核不能无证替换原标定；
5. 日期精度证据不能作为正式准用依据；
6. 复核消费凭据后把认可的设备版本回写到报告复核入口。
"""
from __future__ import annotations

import pytest

from app.migration import MIGRATION_BATCH, import_supplementary_report, migrate_legacy_lab_dates
from app.services.calibration import CalibrationCredentialService
from app.services.review import ReportReviewService
from app.store import store
from app.temporal import OccurrencePrecision, parse_occurrence, parse_instant_window


@pytest.fixture(autouse=True)
def reset_store():
    """每个用例回到种子数据的干净状态（含空台账）。"""
    from app.seed import SEED_ROWS
    store._tables = {
        name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
    }
    for name in ("calib_credential", "report_review", "migration_log", "import_log"):
        store._tables[name] = []
    yield


class TestTemporalTypes:
    def test_legacy_date_keeps_date_precision(self):
        occ = parse_occurrence("2026-09-15")
        assert occ.precision == OccurrencePrecision.DATE
        assert occ.is_instant is False
        assert occ.instant_utc is None
        assert occ.day.isoformat() == "2026-09-15"
        assert occ.raw == "2026-09-15"

    def test_naive_datetime_without_timezone_stays_date_precision(self):
        # 有时分但无时区：不能虚构时区。
        occ = parse_occurrence("2026-09-15T14:30:00")
        assert occ.precision == OccurrencePrecision.DATE
        assert occ.instant_utc is None

    def test_zoned_instant_converts_to_utc_once(self):
        occ = parse_occurrence("2026-09-15T14:30:00+08:00")
        assert occ.precision == OccurrencePrecision.INSTANT
        assert occ.instant_utc is not None
        # 14:30 +08:00 == 06:30 UTC
        assert occ.instant_utc.isoformat() == "2026-09-15T06:30:00+00:00"
        assert occ.source_offset == "+08:00"
        assert occ.day.isoformat() == "2026-09-15"

    def test_utc_suffix_and_offset_equivalent(self):
        a = parse_occurrence("2026-09-15T06:30:00Z")
        b = parse_occurrence("2026-09-15T14:30:00+08:00")
        assert a.instant_utc == b.instant_utc

    def test_window_endpoints_local_wall_clock(self):
        start, end = parse_instant_window("2026-09-15 09:00", "2026-09-15 17:00")
        assert start.isoformat() == "2026-09-15T01:00:00+00:00"
        assert end.isoformat() == "2026-09-15T09:00:00+00:00"

    def test_window_rejects_inverted_range(self):
        with pytest.raises(ValueError):
            parse_instant_window("2026-09-15 17:00", "2026-09-15 09:00")


class TestLegacyMigration:
    def test_migration_marks_all_legacy_rows_date_precision(self):
        stats = migrate_legacy_lab_dates()
        assert stats["migrated"] == 5
        for row in store.rows("lab_test"):
            if row["试验日期"]:
                assert row["发生精度"] == "date"
                assert row["发生时刻"]["precision"] == "date"
                assert row["发生时刻"]["instant_utc"] is None
                assert row["迁移批次"] == MIGRATION_BATCH
                # 旧日期串原样保留。
                assert row["试验日期"] == row["发生时刻"]["day"]

    def test_migration_is_idempotent(self):
        first = migrate_legacy_lab_dates()
        second = migrate_legacy_lab_dates()
        assert first["migrated"] == 5
        assert second["migrated"] == 0 and second["skipped"] == 5
        # 没有任何记录被二次加工。
        occurrences = [tuple(sorted(row["发生时刻"].items())) for row in store.rows("lab_test") if row.get("发生时刻")]
        migrate_legacy_lab_dates()
        again = [tuple(sorted(row["发生时刻"].items())) for row in store.rows("lab_test") if row.get("发生时刻")]
        assert occurrences == again

    def test_legacy_date_query_still_works(self):
        migrate_legacy_lab_dates()
        service = __import__("app.services.lab_test", fromlist=["LabTestService"]).LabTestService()
        items, total = service.list_entries(filters={"试验日期": "2026-09-15"})
        assert total == 1
        assert items[0]["试验编号"] == "SY-A1-01"

    def test_empty_legacy_date_not_fabricated(self):
        migrate_legacy_lab_dates()
        blank = next(row for row in store.rows("lab_test") if row["试验编号"] == "SY-A2-01")
        assert blank["发生时刻"] is None
        assert blank["发生精度"] == "unknown"


class TestSupplementaryImport:
    def setup_method(self):
        migrate_legacy_lab_dates()

    def test_import_zoned_supplement_creates_instant_record(self):
        entry, message, created = import_supplementary_report({
            "试验编号": "SY-A1-04",
            "样品编号": "TY-A1-02",
            "试验项目": "补报固结试验",
            "试验时刻": "2026-09-15T14:30:00+08:00",
            "试验人": "周试验员",
            "补报导入号": "IMP-0001",
        })
        assert created is True
        assert entry["发生精度"] == "instant"
        assert entry["发生时刻"]["instant_utc"] == "2026-09-15T06:30:00+00:00"
        assert entry["试验日期"] == "2026-09-15"

    def test_repeated_import_confirmed_once(self):
        payload = {
            "试验编号": "SY-A1-04",
            "样品编号": "TY-A1-02",
            "试验项目": "补报固结试验",
            "试验时刻": "2026-09-15T14:30:00+08:00",
            "补报导入号": "IMP-0002",
        }
        first, _, created_first = import_supplementary_report(payload)
        second, message, created_second = import_supplementary_report(payload)
        assert created_first is True and created_second is False
        assert "已确认过迁移" in message
        assert first is second
        assert len(store.import_log()) == 1
        assert len([r for r in store.rows("lab_test") if r["试验编号"] == "SY-A1-04"]) == 1

    def test_cross_timezone_reimport_does_not_shift_again(self):
        payload = {
            "试验编号": "SY-A1-05",
            "试验时刻": "2026-09-15T14:30:00+08:00",
            "补报导入号": "IMP-0003",
        }
        entry, _, _ = import_supplementary_report(payload)
        stored = entry["发生时刻"]["instant_utc"]
        # 用另一时区表述同一绝对时刻再次导入，UTC 结果必须一致且不新增记录。
        again, _, created = import_supplementary_report({
            "试验编号": "SY-A1-05",
            "试验时刻": "2026-09-15T06:30:00Z",
            "补报导入号": "IMP-0003",
        })
        assert created is False
        assert again["发生时刻"]["instant_utc"] == stored

    def test_import_requires_timezone(self):
        entry, message, created = import_supplementary_report({
            "试验编号": "SY-A1-06",
            "试验时刻": "2026-09-15T14:30:00",
        })
        assert entry is None and created is False
        assert "时区" in message


class TestCalibrationCredentials:
    def setup_method(self):
        self.service = CalibrationCredentialService()
        self.reg, msg = self.service.register_credential({
            "仪器名称": "全自动三轴仪",
            "仪器编号": "EQUI-SZ-001",
            "生效开始": "2026-09-15 09:00",
            "生效结束": "2026-09-15 17:00",
            "标定机构": "省计量院",
            "标定人": "设备管理员",
            "关联历史标定id": 1,
        })
        assert self.reg["凭据状态"] == "confirmed"

    def test_confirmed_credential_covers_0900_and_1700_boundaries(self):
        for raw in ("2026-09-15T09:00:00+08:00", "2026-09-15T17:00:00+08:00",
                    "2026-09-15T14:30:00+08:00"):
            result = self.service.verify_for_occurrence(
                "EQUI-SZ-001", parse_occurrence(raw).to_payload())
            assert result["accepted"] is True, raw
            assert result["credential"]["凭据编号"] == "CRED-EQUI-SZ-001-V1"

    def test_outside_window_not_covered(self):
        result = self.service.verify_for_occurrence(
            "EQUI-SZ-001",
            parse_occurrence("2026-09-15T17:01:00+08:00").to_payload())
        assert result["accepted"] is False

    def test_pending_amendment_does_not_replace_confirmed_credential(self):
        amendment, msg = self.service.amend_credential({
            "仪器编号": "EQUI-SZ-001",
            "生效开始": "2026-09-15 09:00",
            "生效结束": "2026-09-15 12:00",  # 拟缩小准用范围
            "准用范围": "仅限常规物理力学试验",
            "登记时刻": "2026-09-15T14:00:00+08:00",
        })
        assert amendment["凭据状态"] == "pending"
        assert "旧确认版仍有效" in msg
        # 14:30 的试验仍由 V1 旧证覆盖，pending 的 V2 不被引用。
        result = self.service.verify_for_occurrence(
            "EQUI-SZ-001",
            parse_occurrence("2026-09-15T14:30:00+08:00").to_payload())
        assert result["accepted"] is True
        assert result["credential"]["版本号"] == 1
        # 缩小后的窗口本会排除 14:30，但因未确认而不生效。
        assert amendment["生效结束_utc"] == "2026-09-15T04:00:00+00:00"

    def test_date_only_occurrence_is_informational_only(self):
        result = self.service.verify_for_occurrence(
            "EQUI-SZ-001", parse_occurrence("2026-09-15").to_payload())
        assert result["accepted"] is False
        assert result["basis"] == "date_only"
        assert result["credential"] is not None  # 有按天参考候选

    def test_amendment_requires_prior_confirmed(self):
        entry, message = self.service.amend_credential({
            "仪器编号": "EQUI-UNKNOWN",
            "生效开始": "2026-09-15 09:00",
            "生效结束": "2026-09-15 17:00",
        })
        assert entry is None and "没有已确认凭据" in message


class TestReportReview:
    def setup_method(self):
        migrate_legacy_lab_dates()
        self.cred = CalibrationCredentialService()
        self.cred.register_credential({
            "仪器名称": "全自动三轴仪",
            "仪器编号": "EQUI-SZ-001",
            "生效开始": "2026-09-15 09:00",
            "生效结束": "2026-09-15 17:00",
            "关联历史标定id": 1,
        })
        self.review = ReportReviewService()

    def test_historical_report_trace_keeps_original_calib_links(self):
        # 报告2 是已发布的 BG-PROJ-0003；报告1 PROJ-0001 的链路能回查到三轴仪标定。
        trace = self.review.trace_historical_report(1)
        assert trace["found"] is True
        assert any(link["仪器编号"] == "EQUI-SZ-001" for link in trace["links"])
        link = next(link for link in trace["links"] if link["仪器编号"] == "EQUI-SZ-001")
        assert link["source"] == "equipment_calib"
        assert "SY-A1-01" in link["关联试验"]

    def test_review_rejected_for_date_only_legacy_test(self):
        # lab id=1 是迁移后的日期精度记录（2026-09-15）。
        entry, message, accepted = self.review.submit_review({
            "报告id": 1, "试验记录id": 1, "仪器编号": "EQUI-SZ-001",
        })
        assert accepted is False
        assert entry["复核状态"] == "待补证"
        assert entry["认可凭据编号"] is None
        # 报告复核入口未被写入设备版本。
        report = store.find("survey_report", 1)
        assert "复核入口" not in report

    def test_review_accepted_for_zoned_supplement_and_writes_back_version(self):
        supplement, _, _ = import_supplementary_report({
            "试验编号": "SY-A1-04",
            "样品编号": "TY-A1-02",
            "试验项目": "补报固结试验",
            "试验时刻": "2026-09-15T14:30:00+08:00",
            "补报导入号": "IMP-0010",
        })
        entry, message, accepted = self.review.submit_review({
            "报告id": 1, "试验记录id": supplement["id"], "仪器编号": "EQUI-SZ-001",
        })
        assert accepted is True
        assert entry["认可凭据编号"] == "CRED-EQUI-SZ-001-V1"
        assert entry["认可设备版本"] == 1
        report = store.find("survey_report", 1)
        assert report["复核入口"][0]["认可凭据编号"] == "CRED-EQUI-SZ-001-V1"
        assert "已回写" in message

    def test_pending_amendment_means_review_still_uses_old_credential(self):
        self.cred.amend_credential({
            "仪器编号": "EQUI-SZ-001",
            "生效开始": "2026-09-15 09:00",
            "生效结束": "2026-09-15 12:00",
            "准用范围": "仅限常规物理力学试验",
        })
        supplement, _, _ = import_supplementary_report({
            "试验编号": "SY-A1-07",
            "试验时刻": "2026-09-15T14:30:00+08:00",
            "补报导入号": "IMP-0011",
        })
        entry, _, accepted = self.review.submit_review({
            "报告id": 1, "试验记录id": supplement["id"], "仪器编号": "EQUI-SZ-001",
        })
        assert accepted is True
        assert entry["认可设备版本"] == 1  # 实际引用旧版 V1，而非待确认 V2

    def test_review_rejected_when_no_credential_covers_instant(self):
        supplement, _, _ = import_supplementary_report({
            "试验编号": "SY-A1-08",
            "试验时刻": "2026-09-16T10:00:00+08:00",
            "补报导入号": "IMP-0012",
        })
        entry, _, accepted = self.review.submit_review({
            "报告id": 1, "试验记录id": supplement["id"], "仪器编号": "EQUI-SZ-001",
        })
        assert accepted is False
        assert "未明确覆盖" in entry["核验说明"]

    def test_new_review_cannot_silently_replace_historical_calib(self):
        self.review.trace_historical_report(1)
        original = store.find("equipment_calib", 1)
        snapshot = dict(original)
        self.review.submit_review({
            "报告id": 1, "试验记录id": 1, "仪器编号": "EQUI-SZ-001",
        })
        assert store.find("equipment_calib", 1) == snapshot
