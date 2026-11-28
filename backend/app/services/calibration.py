"""仪器标定时刻取证凭据领域服务。

凭据（calibration credential）与通用标定记录（equipment_calib）的分工：

- equipment_calib 保留历史标定登记，已发布报告的仪器关联仍可回查，迁移后新复核
  不能无证替换其原标定记录；
- calib_credential 是带明确生效窗口的「时刻取证凭据」，只有 ``confirmed`` 状态
  的版本才能作为设备准用依据被报告复核消费。

版本规则：

- 同一台仪器可以登记多版凭据；09:00 确认的凭据明确覆盖当天 09:00–17:00；
- 14:00 的「更正」拟缩小准用范围，登记后处于 ``pending``（未确认、未撤销旧证），
  旧确认版仍然有效，核验时不得被 pending 版本顶替；
- 未明确覆盖试验发生时刻的证据不能认作新的正式准用依据。
"""
from __future__ import annotations

from datetime import timezone
from typing import Any

from app.store import store
from app.temporal import (
    OccurrencePrecision,
    date_covers,
    instant_covers,
    parse_instant_window,
)

DISPLAY_TZ = "Asia/Shanghai"


class CalibrationCredentialService:
    """时刻取证凭据的登记、更正与核验。"""

    def register_credential(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """登记一版标定办理凭据并直接确认（对应 09:00 的确认标定）。"""
        error = self._validate_required(values)
        if error:
            return None, error
        try:
            start_utc, end_utc = parse_instant_window(
                str(values["生效开始"]), str(values["生效结束"]), DISPLAY_TZ)
        except ValueError as exc:
            return None, str(exc)

        equipment_no = str(values["仪器编号"]).strip()
        rows = store.credentials()
        version = sum(1 for row in rows if row.get("仪器编号") == equipment_no) + 1
        entry = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "凭据编号": f"CRED-{equipment_no}-V{version}",
            "仪器名称": str(values.get("仪器名称") or "").strip(),
            "仪器编号": equipment_no,
            "版本号": version,
            "凭据状态": "confirmed",
            "准用范围": str(values.get("准用范围") or "全项目准用"),
            "生效开始_utc": start_utc.isoformat(),
            "生效结束_utc": end_utc.isoformat(),
            "展示时区": DISPLAY_TZ,
            "登记时刻_utc": str(values.get("登记时刻") or ""),
            "标定机构": str(values.get("标定机构") or "").strip(),
            "标定人": str(values.get("标定人") or "").strip(),
            "关联历史标定id": values.get("关联历史标定id"),
            "更正说明": "",
        }
        rows.append(entry)
        return entry, f"凭据{entry['凭据编号']}已确认，生效窗口明确"

    def amend_credential(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """对已确认凭据发一版更正（对应 14:00 拟缩小准用范围）。

        更正默认 ``pending``：未确认前不撤销旧证，也不参与正式准用判断。
        """
        equipment_no = str(values.get("仪器编号") or "").strip()
        if not equipment_no:
            return None, "更正必须指定仪器编号"
        rows = store.credentials()
        prior = [row for row in rows if row.get("仪器编号") == equipment_no]
        if not any(row.get("凭据状态") == "confirmed" for row in prior):
            return None, f"仪器{equipment_no}没有已确认凭据，无可更正对象"
        try:
            start_utc, end_utc = parse_instant_window(
                str(values["生效开始"]), str(values["生效结束"]), DISPLAY_TZ)
        except ValueError as exc:
            return None, str(exc)

        version = len(prior) + 1
        entry = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "凭据编号": f"CRED-{equipment_no}-V{version}",
            "仪器名称": str(values.get("仪器名称") or prior[-1].get("仪器名称", "")).strip(),
            "仪器编号": equipment_no,
            "版本号": version,
            "凭据状态": "pending",
            "准用范围": str(values.get("准用范围") or prior[-1].get("准用范围", "")),
            "生效开始_utc": start_utc.isoformat(),
            "生效结束_utc": end_utc.isoformat(),
            "展示时区": DISPLAY_TZ,
            "登记时刻_utc": str(values.get("登记时刻") or ""),
            "标定机构": str(values.get("标定机构") or prior[-1].get("标定机构", "")).strip(),
            "标定人": str(values.get("标定人") or prior[-1].get("标定人", "")).strip(),
            "关联历史标定id": values.get("关联历史标定id") or prior[-1].get("关联历史标定id"),
            "更正说明": str(values.get("更正说明") or "拟缩小准用范围，待确认"),
        }
        rows.append(entry)
        return entry, (f"更正版{entry['凭据编号']}已登记为待确认；旧确认版仍有效，"
                       "在更正确认前继续作为正式准用依据")

    def confirm_amendment(self, credential_id: int) -> tuple[dict[str, Any] | None, str]:
        """确认一版 pending 更正；确认后旧版窗口外不再准用（本场景暂不调用）。"""
        entry = store.find("calib_credential", credential_id)
        if entry is None:
            return None, f"凭据 {credential_id} 不存在"
        if entry.get("凭据状态") != "pending":
            return None, "只有待确认的更正版可以执行确认"
        entry["凭据状态"] = "confirmed"
        return entry, f"更正版{entry['凭据编号']}已确认生效"

    def verify_for_occurrence(
        self, equipment_no: str, occurrence: dict[str, Any], *, scope: str | None = None,
    ) -> dict[str, Any]:
        """核验某台仪器在试验发生时刻是否持有有效凭据。

        - 明确时刻：只接受 ``confirmed`` 且窗口闭区间覆盖该 UTC 时刻的版本；
          pending 更正一律不认可；
        - 日期精度：只能做按天宽松核对，结论标记 ``informational``，不能作为
          正式准用依据。
        """
        rows = [
            row for row in store.credentials()
            if row.get("仪器编号") == equipment_no and row.get("凭据状态") == "confirmed"
        ]
        precision = occurrence.get("precision")
        if precision == OccurrencePrecision.INSTANT.value:
            from datetime import datetime
            instant_utc = datetime.fromisoformat(occurrence["instant_utc"])
            if instant_utc.tzinfo is None:
                instant_utc = instant_utc.replace(tzinfo=timezone.utc)
            covered = [
                row for row in rows
                if instant_covers(
                    self._as_utc(row["生效开始_utc"]),
                    self._as_utc(row["生效结束_utc"]),
                    instant_utc,
                ) and (scope is None or scope in str(row.get("准用范围", "")))
            ]
            if not covered:
                return {
                    "accepted": False,
                    "basis": "instant",
                    "reason": "没有已确认凭据明确覆盖该试验发生时刻，未明确覆盖的证据不得准用",
                    "credential": None,
                }
            chosen = covered[-1]
            return {
                "accepted": True,
                "basis": "instant",
                "reason": f"凭据{chosen['凭据编号']}已确认且明确覆盖试验发生时刻",
                "credential": chosen,
            }

        # 日期精度：只能回查式宽松核对。
        from datetime import date
        day = date.fromisoformat(occurrence["day"])
        loose = [
            row for row in rows
            if date_covers(
                self._as_utc(row["生效开始_utc"]),
                self._as_utc(row["生效结束_utc"]),
                day,
                DISPLAY_TZ,
            )
        ]
        return {
            "accepted": False,
            "basis": "date_only",
            "reason": "旧记录只有日期精度，按天核对仅作回查参考，不能作为正式准用依据",
            "credential": loose[-1] if loose else None,
            "informational_candidates": [row["凭据编号"] for row in loose],
        }

    def list_credentials(self, equipment_no: str | None = None) -> list[dict[str, Any]]:
        rows = store.credentials()
        if equipment_no:
            rows = [row for row in rows if row.get("仪器编号") == equipment_no]
        return rows

    @staticmethod
    def _as_utc(value: str):
        from datetime import datetime
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    @staticmethod
    def _validate_required(values: dict[str, Any]) -> str:
        for field in ("仪器编号", "生效开始", "生效结束"):
            if not str(values.get(field) or "").strip():
                return f"凭据登记缺少必填字段：{field}"
        return ""
