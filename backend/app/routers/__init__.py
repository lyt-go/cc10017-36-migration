"""业务路由汇总：时刻取证专用路由在前，通用模块资源路由兜底。"""
from __future__ import annotations

from app.routers import resource, temporal

ROUTERS = [temporal, resource]
