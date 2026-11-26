import enum


class Role(str, enum.Enum):
    receiver = "receiver"          # 接收员
    dismantler = "dismantler"      # 拆解员
    safety = "safety"              # 安全工程师
    warehouse = "warehouse"        # 仓库
    downstream = "downstream"      # 下游买家（签收端）
    admin = "admin"                # 中心管理员（整批隔离等）
    station_ops = "station_ops"    # 储能站运行值班（记录告警、拓扑、执行切换）
    manufacturer = "manufacturer"  # 电池厂家（复核模组）
    installer = "installer"        # 安装人员（隔离、更换、复测）
    owner = "owner"                # 业主（确认供电方案）


class PackStatus(str, enum.Enum):
    received = "received"            # 接收
    quarantined = "quarantined"      # 隔离
    dismantling = "dismantling"      # 拆解
    pending_inspection = "pending_inspection"  # 待检
    pending_approval = "pending_approval"      # 待审批
    reusable = "reusable"            # 可复用（梯次利用批准）
    pending_recycle = "pending_recycle"        # 待回收
    outbound = "outbound"            # 已出库


class BatchStatus(str, enum.Enum):
    open_batch = "open"
    frozen = "frozen"                # 整批隔离
    closed = "closed"                # 已结清


class InspectionResult(str, enum.Enum):
    pass_ = "pass"
    fail = "fail"
    pending = "pending"


class ApprovalDecision(str, enum.Enum):
    echelon = "echelon"              # 梯次利用
    recycle = "recycle"              # 回收
    reinspect = "reinspect"          # 退回补检（旧放行单失效）


class ReleaseStatus(str, enum.Enum):
    active = "active"
    voided = "voided"                # 退回补检后失效
    superseded = "superseded"        # 被新版本替代


class PickingStatus(str, enum.Enum):
    waiting = "waiting"              # 待拣货
    corrected = "corrected"          # 已更正（放行单失效后）
    picked = "picked"
    cancelled = "cancelled"


class OutboundStatus(str, enum.Enum):
    created = "created"              # 出库单已建（限数量/用途/收货人）
    notified = "notified"            # 已通知下游
    shipped = "shipped"              # 已装车出库
    rejected = "rejected"            # 买家拒收 -> 退回隔离待复核
    recalled = "recalled"            # 召回
    returned = "returned"            # 退运
    signed = "signed"                # 已签收


class Disposition(str, enum.Enum):
    echelon = "echelon"
    recycle = "recycle"
    quarantine_review = "quarantine_review"


class ModuleStatus(str, enum.Enum):
    linked = "linked"                       # 已建立父子关系
    quarantine_review = "quarantine_review"  # 隔离待核（父子关系无法确认）
    reusable = "reusable"                   # 可复用库存
    pending_recycle = "pending_recycle"     # 待回收
    outbound = "outbound"                   # 已出库
    rejected_returned = "rejected_returned"  # 拒收退回隔离待复核


class WorkOrderStatus(str, enum.Enum):
    created = "created"
    in_progress = "in_progress"
    pending_verification = "pending_verification"  # 待核工单
    completed = "completed"


class QuarantineScope(str, enum.Enum):
    batch = "batch"     # 整批隔离
    single = "single"   # 单包隔离


class TransportEventType(str, enum.Enum):
    collision = "collision"   # 碰撞
    water = "water"           # 浸水
    thermal = "thermal"       # 热事件


# ---------- 储能站温升告警处置与客户复电 ----------

class StationIncidentStatus(str, enum.Enum):
    alarming = "alarming"              # 已记录告警与支路拓扑
    reviewing = "reviewing"            # 厂家复核中
    isolating = "isolating"            # 隔离异常支路
    replacing = "replacing"            # 更换模组中
    retesting = "retesting"            # 更换后复测
    awaiting_owner = "awaiting_owner"  # 待业主确认供电方案
    restored = "restored"              # 已恢复供电
    closed = "closed"                  # 事件闭环


class BranchKind(str, enum.Enum):
    battery = "battery"  # 直流电池支路
    genset = "genset"    # 备用柴油机组


class BranchStatus(str, enum.Enum):
    connected = "connected"  # 在线带载
    isolated = "isolated"    # 已断开隔离
    standby = "standby"      # 备用待启
    online = "online"        # 已启动带载


class SupplyPlanCode(str, enum.Enum):
    single_branch = "single_branch"  # 方案 A：隔离 R1、切除 6kW 辅助负荷，R2 带关键负荷
    genset = "genset"                # 方案 B：停开两条电池支路，切至 60kW 备用机组


class ReadingStage(str, enum.Enum):
    initial = "initial"                # 处置前计量
    post_shedding = "post_shedding"    # 切除辅助负荷后的计量（合闸前必须确认）
    after_transfer = "after_transfer"  # 切换至机组后的计量
    after_repair = "after_repair"      # 更换复测完成、支路重新投入后的计量


class SwitchAction(str, enum.Enum):
    open_branch = "open_branch"              # 断开支路（隔离）
    close_branch = "close_branch"            # 合闸支路（必须凭合格计量读数）
    shed_auxiliary = "shed_auxiliary"         # 切除可延后恢复的辅助负荷
    start_genset = "start_genset"            # 启动备用机组
    transfer_to_genset = "transfer_to_genset"  # 停开电池支路并切至机组
    restore_auxiliary = "restore_auxiliary"   # 恢复辅助负荷


class SwitchStatus(str, enum.Enum):
    planned = "planned"
    executed = "executed"


class ReviewResult(str, enum.Enum):
    pending = "pending"
    sensor_fault = "sensor_fault"      # 传感器故障（非模组本体异常）
    module_anomaly = "module_anomaly"  # 确认模组异常


class RecallCandidateStatus(str, enum.Enum):
    none = "none"
    active = "active"
    withdrawn = "withdrawn"


class TemporarySupplyReason(str, enum.Enum):
    replacement_late = "replacement_late"  # 替换件迟到
    module_anomaly = "module_anomaly"      # 模组异常待换
    other = "other"


class PermitStatus(str, enum.Enum):
    issued = "issued"      # 已签发，可用于本次切换
    closed = "closed"      # 切换完成，许可关闭
    revoked = "revoked"    # 撤回，禁止继续操作


class InventoryStatus(str, enum.Enum):
    available = "available"  # 同批备件，可领用
    frozen = "frozen"        # 同批未装件被冻结，不得领用
    installed = "installed"  # 已安装于站点（即告警模组）
    removed = "removed"      # 已拆下（拆下件仍指回原槽位）
    late = "late"            # 替换件迟到


class RetestResult(str, enum.Enum):
    pending = "pending"
    pass_ = "pass"
    fail = "fail"
