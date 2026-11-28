"""时刻取证工作流接口：存量迁移、补报导入、凭据登记/更正、报告复核核验。

这些接口不属于通用 18 模块资源路由，单独挂载在 /api/temporal 下，避免污染
通用 CRUD 契约（列表 {items,total,page,size}、动作 {ok,message}）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.migration import import_supplementary_report, migrate_legacy_lab_dates
from app.services.calibration import CalibrationCredentialService
from app.services.review import ReportReviewService
from app.store import store

router = APIRouter(prefix="/api/temporal", tags=["时刻取证"])


class ValuesPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class IdPayload(BaseModel):
    报告id: int
    试验记录id: int
    仪器编号: str


@router.post("/lab-test/migrate")
def run_migration() -> dict[str, Any]:
    """把存量室内试验日期迁移为带精度标记的发生时刻结构（幂等）。"""
    stats = migrate_legacy_lab_dates()
    return {"ok": True, "message": "存量试验日期迁移已确认", **stats}


@router.post("/lab-test/supplementary-import")
def supplementary_import(payload: ValuesPayload) -> dict[str, Any]:
    """试验员补报带时区的试验时刻，反复导入同一补报只确认一次。"""
    entry, message, created = import_supplementary_report(payload.values)
    return {"ok": entry is not None, "message": message, "created": created, "entry": entry}


@router.get("/lab-test/{entry_id}/occurrence")
def get_occurrence(entry_id: int) -> dict[str, Any]:
    """回查某条试验记录的发生时刻取证信息（含精度与原始串）。"""
    lab = store.find("lab_test", entry_id)
    if lab is None:
        return {"ok": False, "message": f"试验记录 {entry_id} 不存在"}
    return {
        "ok": True,
        "试验编号": lab.get("试验编号"),
        "试验日期": lab.get("试验日期"),
        "发生精度": lab.get("发生精度"),
        "发生时刻": lab.get("发生时刻"),
        "补报导入号": lab.get("补报导入号"),
        "迁移批次": lab.get("迁移批次"),
    }


@router.post("/calibration/credentials")
def register_credential(payload: ValuesPayload) -> dict[str, Any]:
    """登记一份当天生效窗口的标定凭据并确认（如 09:00–17:00）。"""
    service = CalibrationCredentialService()
    entry, message = service.register_credential(payload.values)
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.post("/calibration/credentials/amend")
def amend_credential(payload: ValuesPayload) -> dict[str, Any]:
    """发一版待确认的更正（如 14:00 拟缩小准用范围），不撤销旧证。"""
    service = CalibrationCredentialService()
    entry, message = service.amend_credential(payload.values)
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.post("/calibration/credentials/{credential_id}/confirm")
def confirm_credential(credential_id: int) -> dict[str, Any]:
    """确认待确认的更正版（场景中暂不使用，保留完整状态机）。"""
    service = CalibrationCredentialService()
    entry, message = service.confirm_amendment(credential_id)
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.get("/calibration/credentials")
def list_credentials(仪器编号: str | None = None) -> dict[str, Any]:
    service = CalibrationCredentialService()
    items = service.list_credentials(仪器编号)
    return {"items": items, "total": len(items)}


@router.get("/reports/{report_id}/trace")
def trace_report(report_id: int) -> dict[str, Any]:
    """历史报告仪器关联回查：只回查原标定记录，不做替换。"""
    return ReportReviewService().trace_historical_report(report_id)


@router.post("/reviews")
def submit_review(payload: IdPayload) -> dict[str, Any]:
    """提交报告复核：消费时刻取证凭据，受理后回写认可的设备版本。"""
    entry, message, accepted = ReportReviewService().submit_review(payload.model_dump())
    return {"ok": entry is not None, "accepted": accepted, "message": message, "entry": entry}


@router.get("/reviews")
def list_reviews(报告id: int | None = None) -> dict[str, Any]:
    items = ReportReviewService().list_reviews(报告id)
    return {"items": items, "total": len(items)}
