"""业务路由汇总：外委修理专用路由先于通用资源路由注册，避免动态路径抢占。"""
from __future__ import annotations

from app.routers import external_repair, resource

ROUTERS = [external_repair, resource]
