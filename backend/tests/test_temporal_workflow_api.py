"""端到端工作流测试：复现任务给定的完整业务剧本。

剧本顺序：
1. 登记当天 09:00–17:00 生效并确认的标定凭据；
2. 发 14:00 的更正（拟缩小准用范围，待确认、不撤销旧证）；
3. 旧报告只有日期时先做仪器关联回查；
4. 补报带时区的 14:30 试验记录（含反复导入幂等、跨时区不重复偏移）；
5. 在更正未定时提交报告复核；
6. 查看复核是否受理及实际引用的设备版本。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import SEED_ROWS
from app.store import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_store():
    store._tables = {
        name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
    }
    for name in ("calib_credential", "report_review", "migration_log", "import_log"):
        store._tables[name] = []
    yield


def test_full_temporal_evidence_workflow():
    # ---- 存量迁移：旧日期保留日期精度 -------------------------------
    resp = client.post("/api/temporal/lab-test/migrate")
    assert resp.status_code == 200
    assert resp.json()["migrated"] == 5
    # 再跑一次：只确认一次迁移。
    second = client.post("/api/temporal/lab-test/migrate").json()
    assert second["migrated"] == 0 and second["skipped"] == 5

    legacy = client.get("/api/temporal/lab-test/1/occurrence").json()
    assert legacy["发生精度"] == "date"
    assert legacy["发生时刻"]["instant_utc"] is None
    # 旧日期查询仍然可用。
    listed = client.get("/api/lab_test", params={"试验日期": "2026-09-15"}).json()
    assert listed["total"] == 1 and listed["items"][0]["试验编号"] == "SY-A1-01"

    # ---- 步骤1：登记 09:00–17:00 生效的标定凭据并确认 ---------------
    reg = client.post("/api/temporal/calibration/credentials", json={"values": {
        "仪器名称": "全自动三轴仪",
        "仪器编号": "EQUI-SZ-001",
        "生效开始": "2026-09-15 09:00",
        "生效结束": "2026-09-15 17:00",
        "标定机构": "省计量院",
        "标定人": "设备管理员",
        "关联历史标定id": 1,
    }})
    assert reg.status_code == 200
    reg_body = reg.json()
    assert reg_body["ok"] is True
    assert reg_body["entry"]["凭据状态"] == "confirmed"
    assert reg_body["entry"]["生效开始_utc"] == "2026-09-15T01:00:00+00:00"
    assert reg_body["entry"]["生效结束_utc"] == "2026-09-15T09:00:00+00:00"

    # ---- 步骤2：14:00 更正，待确认，旧证不撤销 -----------------------
    amend = client.post("/api/temporal/calibration/credentials/amend", json={"values": {
        "仪器编号": "EQUI-SZ-001",
        "生效开始": "2026-09-15 09:00",
        "生效结束": "2026-09-15 12:00",
        "准用范围": "仅限常规物理力学试验",
        "登记时刻": "2026-09-15T14:00:00+08:00",
    }}).json()
    assert amend["ok"] is True
    assert amend["entry"]["凭据状态"] == "pending"
    credentials = client.get("/api/temporal/calibration/credentials",
                             params={"仪器编号": "EQUI-SZ-001"}).json()["items"]
    assert len(credentials) == 2
    assert [c["凭据状态"] for c in credentials] == ["confirmed", "pending"]

    # ---- 步骤3：旧报告（只有日期）先回查仪器关联 --------------------
    trace = client.get("/api/temporal/reports/1/trace").json()
    assert trace["found"] is True
    assert any(link["仪器编号"] == "EQUI-SZ-001" and link["source"] == "equipment_calib"
               for link in trace["links"])
    # 日期精度直接提交复核：不予受理，且不替换原标定。
    rejected = client.post("/api/temporal/reviews", json={
        "报告id": 1, "试验记录id": 1, "仪器编号": "EQUI-SZ-001",
    }).json()
    assert rejected["accepted"] is False
    assert rejected["entry"]["复核状态"] == "待补证"

    # ---- 步骤4：补报带时区的 14:30 -----------------------------------
    supplement_payload = {
        "values": {
            "试验编号": "SY-A1-04",
            "样品编号": "TY-A1-02",
            "试验项目": "补报固结试验",
            "试验时刻": "2026-09-15T14:30:00+08:00",
            "试验人": "周试验员",
            "补报导入号": "IMP-E2E-01",
        }
    }
    imported = client.post("/api/temporal/lab-test/supplementary-import",
                           json=supplement_payload).json()
    assert imported["ok"] is True and imported["created"] is True
    assert imported["entry"]["发生时刻"]["instant_utc"] == "2026-09-15T06:30:00+00:00"
    assert imported["entry"]["发生精度"] == "instant"

    # 反复导入同一补报：只确认一次。
    repeat = client.post("/api/temporal/lab-test/supplementary-import",
                         json=supplement_payload).json()
    assert repeat["created"] is False and "已确认过迁移" in repeat["message"]

    # 跨时区表述同一时刻：不重复偏移、不新增。
    tz_equiv = client.post("/api/temporal/lab-test/supplementary-import", json={"values": {
        "试验编号": "SY-A1-04",
        "试验时刻": "2026-09-15T06:30:00Z",
        "补报导入号": "IMP-E2E-01",
    }}).json()
    assert tz_equiv["created"] is False
    assert tz_equiv["entry"]["发生时刻"]["instant_utc"] == "2026-09-15T06:30:00+00:00"
    new_id = imported["entry"]["id"]

    # ---- 步骤5/6：更正未定时提交复核，查看受理与引用版本 ------------
    review = client.post("/api/temporal/reviews", json={
        "报告id": 1, "试验记录id": new_id, "仪器编号": "EQUI-SZ-001",
    }).json()
    assert review["accepted"] is True, "14:30 落在旧确认凭据 09:00–17:00 内，应受理"
    assert review["entry"]["认可凭据编号"] == "CRED-EQUI-SZ-001-V1"
    assert review["entry"]["认可设备版本"] == 1  # 实际引用旧版，pending 的 V2 未被引用
    assert "已回写" in review["message"]

    # 报告复核入口可回查认可版本。
    report = client.get("/api/survey_report/1").json()
    writeback = report["复核入口"][0]
    assert writeback["认可凭据编号"] == "CRED-EQUI-SZ-001-V1"
    assert writeback["认可设备版本"] == 1

    # 复核台账留痕。
    reviews = client.get("/api/temporal/reviews", params={"报告id": 1}).json()
    assert reviews["total"] == 2  # 一次待补证 + 一次已受理
    statuses = {item["复核状态"] for item in reviews["items"]}
    assert statuses == {"待补证", "已受理"}

    # 历史标定记录未被无证替换。
    calib = client.get("/api/equipment_calib/1").json()
    assert calib["标定日期"] == "2026-09-01"
    assert "复核入口" not in calib


def test_uncovered_instant_review_is_refused():
    client.post("/api/temporal/lab-test/migrate")
    client.post("/api/temporal/calibration/credentials", json={"values": {
        "仪器编号": "EQUI-SZ-001",
        "生效开始": "2026-09-15 09:00",
        "生效结束": "2026-09-15 17:00",
    }})
    # 17:00 边界覆盖，17:01 不再覆盖。
    boundary = client.post("/api/temporal/lab-test/supplementary-import", json={"values": {
        "试验编号": "SY-X-01",
        "试验时刻": "2026-09-15T17:00:00+08:00",
        "补报导入号": "IMP-X-01",
    }}).json()
    assert client.post("/api/temporal/reviews", json={
        "报告id": 1, "试验记录id": boundary["entry"]["id"], "仪器编号": "EQUI-SZ-001",
    }).json()["accepted"] is True

    outside = client.post("/api/temporal/lab-test/supplementary-import", json={"values": {
        "试验编号": "SY-X-02",
        "试验时刻": "2026-09-15T17:01:00+08:00",
        "补报导入号": "IMP-X-02",
    }}).json()
    refused = client.post("/api/temporal/reviews", json={
        "报告id": 1, "试验记录id": outside["entry"]["id"], "仪器编号": "EQUI-SZ-001",
    }).json()
    assert refused["accepted"] is False
    assert "未明确覆盖" in refused["entry"]["核验说明"]
