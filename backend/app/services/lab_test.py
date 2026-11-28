"""室内试验领域服务"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store
from app.temporal import OccurrencePrecision, parse_occurrence


class LabTestService(BaseModuleService):
    MODULE = "lab_test"
    ENTITY = "试验记录"
    LIST_FIELDS = ["试验编号", "样品编号", "试验项目", "试验方法", "试验结果", "试验人", "试验日期", "备注说明"]
    REQUIRED_FIELDS = ["试验编号", "样品编号", "试验项目"]
    STATUS_ORDER = ["待试验", "试验中", "已报告", "需重做"]
    ACTION_RULES = {"开始试验": "试验中", "提交报告": "已报告", "申请重做": "需重做"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """登记试验：若直接带时区明确的试验时刻，同步完成时刻取证。"""
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        raw_moment = str(values.get("试验时刻") or "").strip()
        if raw_moment:
            try:
                occurrence = parse_occurrence(raw_moment)
            except ValueError:
                occurrence = None
            if occurrence and occurrence.precision == OccurrencePrecision.INSTANT:
                entry["发生时刻"] = occurrence.to_payload()
                entry["发生精度"] = OccurrencePrecision.INSTANT.value
                entry["试验日期"] = occurrence.day.isoformat()
                entry["补报导入号"] = str(values.get("补报导入号") or "")
        if "发生时刻" not in entry:
            entry["发生时刻"] = None
            entry["发生精度"] = "unknown"
        return entry, []

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        """支持按旧日期查询：日期精度记录与明确时刻记录都能被日历日命中。"""
        day_filter = (filters or {}).get("试验日期")
        if day_filter:
            rows = [
                row for row in store.rows(self.MODULE)
                if str(row.get("试验日期") or "") == day_filter
                and (status is None or row.get("status") == status)
            ]
            start = (page - 1) * size
            return rows[start:start + size], len(rows)
        return super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size)
