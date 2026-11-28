"""存量数据迁移：把室内试验的日期型记录迁成可保留明确发生时刻的结构。

迁移规则（与业务约定一一对应）：

1. 旧 ``试验日期`` 只有 ``YYYY-MM-DD`` 或为空：迁移为日期精度记录
   （``发生精度=date``），不补 00:00、不补时区，原始日期串原样保留，旧日期
   查询仍然可用。
2. 迁移是幂等的：同一批存量记录反复执行只确认一次；补报数据反复导入也只确认
   一次（按 ``试验编号`` 去重），已解析出的 UTC 时刻不会被再次换算。
3. 新表与旧表并存：历史已发布报告引用的标定关联保留在原标定记录里，可回查；
   新复核只能引用时刻取证凭据表里已确认的凭据版本，不能无证替换历史标定。
"""
from __future__ import annotations

from typing import Any

from app.store import store
from app.temporal import OccurrencePrecision, parse_occurrence

# 迁移批次标识，反复执行时用于确认幂等。
MIGRATION_BATCH = "legacy-date-migration-v1"


def migrate_legacy_lab_dates() -> dict[str, int]:
    """对全部室内试验记录执行一次存量迁移，返回迁移统计。

    重复调用不会重复迁移：已带 ``发生时刻`` 结构的记录直接跳过。
    """
    rows = store.rows("lab_test")
    migrated = 0
    skipped = 0
    for row in rows:
        if "发生时刻" in row:
            skipped += 1
            continue
        legacy_date = str(row.get("试验日期") or "").strip()
        occurrence = parse_occurrence(legacy_date) if legacy_date else None
        row["发生时刻"] = occurrence.to_payload() if occurrence else None
        row["发生精度"] = occurrence.precision.value if occurrence else "unknown"
        row["迁移批次"] = MIGRATION_BATCH if occurrence else ""
        row["补报导入号"] = row.get("补报导入号", "")
        migrated += 1
    store.migration_log().append({
        "batch": MIGRATION_BATCH,
        "migrated": migrated,
        "skipped": skipped,
        "module": "lab_test",
    })
    return {"migrated": migrated, "skipped": skipped}


def import_supplementary_report(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str, bool]:
    """试验员补报带时区的试验记录（幂等导入）。

    返回 ``(记录, 消息, 是否新建)``。同一 ``试验编号`` 反复导入只确认一次迁移：
    已存在时原样返回既有记录，UTC 时刻保持首次解析结果，不做二次时区换算。
    """
    test_no = str(values.get("试验编号") or "").strip()
    if not test_no:
        return None, "补报缺少试验编号", False
    raw_moment = str(values.get("试验时刻") or "").strip()
    if not raw_moment:
        return None, "补报必须带时区明确的试验时刻", False

    rows = store.rows("lab_test")
    existing = next((row for row in rows if row.get("试验编号") == test_no), None)
    if existing is not None:
        return existing, f"补报{test_no}已确认过迁移，本次导入不重复处理", False

    try:
        occurrence = parse_occurrence(raw_moment)
    except ValueError as exc:
        return None, str(exc), False
    if occurrence.precision != OccurrencePrecision.INSTANT:
        return None, "补报时刻必须带时区偏移，无法确认明确发生时刻", False

    import_no = str(values.get("补报导入号") or f"IMP-{test_no}")
    if any(row.get("补报导入号") == import_no for row in rows if import_no):
        return None, f"导入号{import_no}已使用，拒绝重复导入", False

    entry = {
        "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
        "status": "试验中",
        "pending": True,
        "abnormal": False,
        "试验编号": test_no,
        "样品编号": str(values.get("样品编号") or ""),
        "试验项目": str(values.get("试验项目") or ""),
        "试验方法": str(values.get("试验方法") or "GB/T 50123"),
        "试验结果": str(values.get("试验结果") or ""),
        "试验人": str(values.get("试验人") or ""),
        "试验日期": occurrence.day.isoformat(),
        "备注说明": str(values.get("备注说明") or "试验员补报"),
        "发生时刻": occurrence.to_payload(),
        "发生精度": OccurrencePrecision.INSTANT.value,
        "迁移批次": MIGRATION_BATCH,
        "补报导入号": import_no,
    }
    rows.append(entry)
    store.import_log().append({
        "import_no": import_no,
        "test_no": test_no,
        "raw_moment": raw_moment,
        "stored_utc": occurrence.instant_utc.isoformat() if occurrence.instant_utc else None,
    })
    return entry, f"补报{test_no}已确认迁移，明确发生时刻已取证", True
