"""材料取样领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

芯样批量分样回写的子样也是 material 集合中的行（``记录类别 == '芯样子样'``），
在材料取样清单上执行通用“取样确认”时，转由分样服务按交接回执完成实验室接收，
保证接收编号、实收长度与待复核差额走同一套领域规则。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.store import store


class MaterialService(BaseModuleService):
    MODULE = "material"
    ENTITY = "材料取样"
    OPERATION_TERM = "取样确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["取样编号", "材料类型", "取样日期", "试验室编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["取样编号", "材料类型", "取样日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"取样确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id: int, action: str):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("记录类别") == "芯样子样":
            # 延迟导入避免服务注册表初始化时的循环依赖。
            from app.services.split import split_service

            if action in ("取样确认", "确认接收", "实验室接收", "交接接收"):
                result = split_service.confirm_receipt(entry_id)
            elif action in ("形成交接回执", "分样交接", "交接登记"):
                result = split_service.form_handover(entry_id)
            elif action in ("延后登记补采", "延后用途", "登记待补采", "用途延后"):
                result = split_service.defer_subsample(entry_id)
            else:
                return super()._run_action(entry_id, action)
            if not result.get("ok"):
                return None, result.get("message", "子样操作失败")
            return result.get("entry") or store.find(self.MODULE, entry_id), result["message"]
        return super()._run_action(entry_id, action)
