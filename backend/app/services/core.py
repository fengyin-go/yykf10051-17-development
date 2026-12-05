"""芯样采集领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class CoreService(BaseModuleService):
    MODULE = "core"
    ENTITY = "芯样"
    OPERATION_TERM = "芯样确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["芯样编号", "采集位置", "芯样直径", "层间粘结", "设计长度", "实测长度", "长度单位", "负责人", "附注"]
    REQUIRED_FIELDS = ["芯样编号", "采集位置", "芯样直径"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"芯样确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
