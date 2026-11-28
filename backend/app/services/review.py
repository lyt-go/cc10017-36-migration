"""报告复核领域服务：消费时刻取证凭据，回写认可的设备版本。

复核入口（report_review）的受理规则：

1. 历史已发布报告先回查其仪器关联（equipment_calib 原标定记录），迁移后新复核
   不能无证替换其原标定记录；
2. 新复核引用室内试验记录：试验只有日期精度时，凭据核验只能给参考结论，复核
   不予正式受理（需补报带时区的明确时刻）；
3. 试验带明确发生时刻时，只有 ``confirmed`` 凭据明确覆盖该时刻才受理，并把
   认可的凭据版本（设备版本）回写到复核入口；pending 更正不会被引用；
4. 每次受理都会记录实际引用版本，保证可审计、可回查。
"""
from __future__ import annotations

from typing import Any

from app.services.calibration import CalibrationCredentialService
from app.store import store


class ReportReviewService:
    def __init__(self) -> None:
        self.credentials = CalibrationCredentialService()

    def trace_historical_report(self, report_id: int) -> dict[str, Any]:
        """回查历史报告的仪器/标定关联，不允许新复核无证替换。

        已发布报告引用的试验编号可从其项目链路反查，再对照 equipment_calib
        原标定记录（备注里登记了所用试验编号），把原始标定关联原样列出。
        """
        report = store.find("survey_report", report_id)
        if report is None:
            return {"found": False, "reason": f"报告 {report_id} 不存在", "links": []}

        project_id = report.get("所属项目")
        project_labs = [
            test for test in store.rows("lab_test")
            if self._lab_belongs_to_project(test, project_id)
        ]
        lab_numbers = {str(test.get("试验编号") or "") for test in project_labs}

        links: list[dict[str, Any]] = []
        for calib in store.rows("equipment_calib"):
            note = str(calib.get("备注说明") or "")
            referenced = any(number and number in note for number in lab_numbers)
            if referenced:
                links.append({
                    "calib_id": calib.get("id"),
                    "仪器编号": calib.get("仪器编号"),
                    "仪器名称": calib.get("仪器名称"),
                    "标定日期": calib.get("标定日期"),
                    "status": calib.get("status"),
                    "关联试验": sorted(number for number in lab_numbers if number in note),
                    "原始备注": note,
                    "source": "equipment_calib",
                })
        return {
            "found": True,
            "report": {
                "id": report.get("id"),
                "报告编号": report.get("报告编号"),
                "报告状态": report.get("报告状态"),
                "status": report.get("status"),
            },
            "lab_tests": sorted(lab_numbers),
            "links": links,
            "rule": "历史报告关联仅可回查，新复核须凭时刻取证凭据受理，不得无证替换原标定记录",
        }

    @staticmethod
    def _lab_belongs_to_project(lab: dict[str, Any], project_id: Any) -> bool:
        sample_no = lab.get("样品编号")
        sample = next(
            (row for row in store.rows("soil_sample") if row.get("样品编号") == sample_no),
            None,
        )
        if sample is None:
            return False
        borehole_no = sample.get("取样钻孔")
        borehole = next(
            (row for row in store.rows("borehole_record") if row.get("钻孔编号") == borehole_no),
            None,
        )
        return bool(borehole and borehole.get("所属项目") == project_id)

    def submit_review(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str, bool]:
        """提交一次报告复核，返回 ``(复核记录, 消息, 是否受理)``。"""
        report_id = values.get("报告id")
        lab_test_id = values.get("试验记录id")
        equipment_no = str(values.get("仪器编号") or "").strip()
        if not report_id or not lab_test_id or not equipment_no:
            return None, "复核必须提供报告id、试验记录id与仪器编号", False

        report = store.find("survey_report", int(report_id))
        if report is None:
            return None, f"报告 {report_id} 不存在", False
        lab = store.find("lab_test", int(lab_test_id))
        if lab is None:
            return None, f"试验记录 {lab_test_id} 不存在", False

        occurrence = lab.get("发生时刻")
        if not occurrence:
            return None, "试验记录尚未迁移发生时刻，无法核验设备使用资格", False

        verification = self.credentials.verify_for_occurrence(equipment_no, occurrence)
        rows = store.reviews()
        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "报告id": int(report_id),
            "报告编号": report.get("报告编号"),
            "试验记录id": int(lab_test_id),
            "试验编号": lab.get("试验编号"),
            "仪器编号": equipment_no,
            "发生精度": occurrence.get("precision"),
            "核验依据": verification["basis"],
            "是否受理": bool(verification["accepted"]),
            "认可凭据编号": (verification.get("credential") or {}).get("凭据编号")
            if verification["accepted"] else None,
            "认可设备版本": (verification.get("credential") or {}).get("版本号")
            if verification["accepted"] else None,
            "核验说明": verification["reason"],
            "复核状态": "已受理" if verification["accepted"] else "待补证",
        }
        rows.append(entry)

        if verification["accepted"]:
            # 把认可的设备版本回写到报告的复核入口。
            report.setdefault("复核入口", []).append({
                "review_id": entry["id"],
                "仪器编号": equipment_no,
                "认可凭据编号": entry["认可凭据编号"],
                "认可设备版本": entry["认可设备版本"],
                "试验编号": lab.get("试验编号"),
            })
            return entry, (f"复核已受理：引用{entry['认可凭据编号']}（设备版本V"
                           f"{entry['认可设备版本']}），已回写报告复核入口"), True

        return entry, f"复核暂不受理：{verification['reason']}", False

    def list_reviews(self, report_id: int | None = None) -> list[dict[str, Any]]:
        rows = store.reviews()
        if report_id is not None:
            rows = [row for row in rows if row.get("报告id") == report_id]
        return rows
