"""Stable, public diagnostics. Never include paths or OS error text."""

ERRORS = {
    "INVALID_MANIFEST": (2, "输入不符合结构约定。", "检查编码、字段、标识和依赖关系。"),
    "INVALID_ARGUMENT": (2, "命令或参数错误。", "查看 --help 并指定明确的输入。"),
    "UNSUPPORTED_FORMAT": (2, "不支持此格式或扩展。", "使用 carrypage/1.0 支持的结构。"),
    "LIMIT_EXCEEDED": (2, "输入超过本地限额。", "缩小交接范围后重试。"),
    "UNSAFE_PATH": (3, "路径或文件类型不安全。", "使用本地普通文件和独立目录，移除链接。"),
    "ACCESS_DENIED": (3, "未获得本次操作所需的授权。", "核对操作、版本、期限与本地授权范围。"),
    "CONFIRMATION_REQUIRED": (3, "尚未确认当前计划。", "在本地交互终端核对预览并确认。"),
    "PLAN_CHANGED": (3, "原计划已失效。", "重新预览并确认最新内容、权限和位置。"),
    "CANCELLED": (3, "操作已取消。", "如仍需操作，请重新预览。"),
    "VIEW_CONFLICT": (4, "文本视图与清单不一致。", "对照差异，人工核实并重新生成文本。"),
    "REVISION_CONFLICT": (4, "同修订的内容不一致。", "保留原版，为更改分配新修订。"),
    "INTEGRITY_FAILED": (4, "附件长度或摘要不匹配。", "取得指定版本的完整材料后重新核验。"),
    "DELIVERY_CONFLICT": (4, "投递标识已绑定其他内容。", "检查原投递，为新投递选择不同标识。"),
    "OUTPUT_EXISTS": (4, "目标已被占用。", "请选择未使用的新位置。"),
    "INCOMPLETE_PACKAGE": (4, "缺少指定材料，无法形成完整交付。", "补齐指定版本，或对已声明缺失的导出明确选择 --allow-partial。"),
    "IO_ERROR": (5, "无法完成本地读写。", "检查输入、存储空间和本地目录权限。"),
    "UNAVAILABLE": (5, "当前环境不具备所需能力。", "换用受支持的本地环境。"),
}


class CarryError(Exception):
    def __init__(self, code, message=None, *, details=None):
        self.code = code
        self.exit_code, default, self.next_action = ERRORS[code]
        self.message = message or default
        self.details = details
        super().__init__(self.message)

    def as_dict(self):
        result = dict(code=self.code, message=self.message, next_action=self.next_action)
        if self.details is not None:
            result["details"] = self.details
        return result
