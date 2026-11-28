"""内存数据仓库：给每个业务模块准备一份可筛选、可流转的示例数据。

真实项目里这里会换成数据库访问层；当前实现只依赖标准库，保证克隆下来就能起。

时刻取证相关的三张台账不参与通用 18 模块资源路由：

- ``calib_credential``：仪器标定办理凭据（含生效窗口与确认/更正版本）；
- ``report_review``：报告复核入口（消费凭据后回写认可的设备版本）；
- ``migration_log`` / ``import_log``：迁移与补报导入的幂等台账。
"""
from __future__ import annotations

from typing import Any

from app.seed import SEED_ROWS

# 不进入通用模块清单/概览的内部台账。
LEDGER_TABLES = ("calib_credential", "report_review", "migration_log", "import_log")


class Store:
    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }
        for name in LEDGER_TABLES:
            self._tables[name] = []

    def module_names(self) -> list[str]:
        return sorted(name for name in self._tables if name not in LEDGER_TABLES)

    def rows(self, module: str) -> list[dict[str, Any]]:
        return self._tables.setdefault(module, [])

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        for row in self.rows(module):
            if int(row.get("id", 0)) == entry_id:
                return row
        return None

    def credentials(self) -> list[dict[str, Any]]:
        return self._tables["calib_credential"]

    def reviews(self) -> list[dict[str, Any]]:
        return self._tables["report_review"]

    def migration_log(self) -> list[dict[str, Any]]:
        return self._tables["migration_log"]

    def import_log(self) -> list[dict[str, Any]]:
        return self._tables["import_log"]

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows),
                "pending": sum(1 for row in rows if row.get("pending")),
                "abnormal": sum(1 for row in rows if row.get("abnormal")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "今日新增", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常量", "value": sum(int(item["abnormal"]) for item in modules)},
        ]
        return {"cards": cards, "modules": modules}


store = Store()
