"""Pydantic 请求/响应模型"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


# ---------- auth ----------
class LoginIn(BaseModel):
    username: str


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: str
    team: str | None = None


# ---------- receiving ----------
class TransportEventIn(BaseModel):
    event_type: str = Field(description="collision|water|thermal")
    description: str = ""
    source_doc: str = ""
    case_closed: bool = False


class ReceiveIn(BaseModel):
    batch_no: str
    serial_no: str
    oem: str
    source_vehicle: str
    scan_payload: str = "sim-scanner"
    quarantine_slot: str | None = None
    responsible_team: str | None = None
    events: list[TransportEventIn] = []
    notes: str = ""


class FreezeBatchIn(BaseModel):
    batch_no: str
    reason: str


class QuarantinePackIn(BaseModel):
    serial_no: str
    reason: str


class ReleaseQuarantineIn(BaseModel):
    serial_no: str
    note: str = ""


class UnfreezeBatchIn(BaseModel):
    batch_no: str
    note: str = ""


# ---------- dismantling ----------
class WorkOrderIn(BaseModel):
    serial_no: str
    note: str = ""


class LinkModuleIn(BaseModel):
    work_order_id: int
    module_serial: str
    witness1: str
    witness2: str


class UnknownModuleIn(BaseModel):
    work_order_id: int
    module_serial: str
    reason: str


class ResolveUnknownIn(BaseModel):
    module_serial: str
    parent_serial: str


class RelabelIn(BaseModel):
    entity_type: str = Field(description="pack|module")
    old_serial: str
    new_serial: str
    operator2: str | None = None
    confirm: bool = False


# ---------- inspection ----------
class DeviceIn(BaseModel):
    device_no: str
    name: str
    calibrated_until: datetime


class InspectionIn(BaseModel):
    serial_no: str
    device_no: str
    insulation_pass: bool
    bms_reading_ok: bool
    is_reinspection: bool = False
    note: str = ""


class ThermalCloseIn(BaseModel):
    event_id: int
    closed: bool = True


# ---------- safety ----------
class ApprovalIn(BaseModel):
    serial_no: str
    decision: str = Field(description="echelon|recycle|reinspect")
    purpose: str | None = None
    consignee: str | None = None
    quantity_limit: int | None = None
    rationale: str = ""


# ---------- warehouse ----------
class PickIn(BaseModel):
    picking_id: int


class ShipIn(BaseModel):
    outbound_id: int


class SignOffIn(BaseModel):
    outbound_id: int
    action: str = Field(description="signed|rejected")
    signer: str
    note: str = ""


class RecallIn(BaseModel):
    outbound_id: int
    kind: str = Field(description="recall|return")
    reason: str


class WeighIn(BaseModel):
    serial_no: str
    weight_kg: float


class CloseBatchIn(BaseModel):
    batch_no: str
    explanation: str | None = None


# ---------- station incident / restoration ----------
class IncidentOpenIn(BaseModel):
    site_no: str = Field(default="S1", description="站点编号，默认 S1")
    branch_code: str = Field(default="R1", description="告警所在支路")
    module_serial: str = Field(default="M-R1-07", description="告警模组序列号")
    slot_code: str = Field(default="R1-S07", description="模组原槽位")
    alarm_kelvin: float | None = Field(default=78.5, description="温升读数 K")
    alarm_source: str = Field(default="BMS-ALM-2026-001", description="告警来源/工单号")
    topology_note: str = Field(
        default="R1、R2 为两条可分别断开的直流支路；G1 为 60kW 备用柴油机组",
        description="支路拓扑记录",
    )


class PlanCompareIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None


class PlanSelectIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    plan_code: str = Field(description="single_branch|genset")
    interruption_min: int | None = Field(default=None, description="方案切换中断分钟")
    note: str = ""


class ReadingIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    stage: str = Field(description="initial|post_shedding|after_transfer|after_repair")
    total_load_kw: float
    critical_load_kw: float = 40.0
    auxiliary_load_kw: float = 0.0
    auxiliary_shed: bool = False
    confirmed: bool = False
    note: str = ""


class PermitIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    permit_no: str = Field(default="", description="留空自动编号")
    scope: str = Field(description="isolate_R1 / shed_aux / transfer_genset / restore_R1")
    note: str = ""


class PermitRevokeIn(BaseModel):
    permit_id: int
    reason: str = ""


class NotificationIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    target: str = Field(description="通知对象，如业主/医院通信值班/调度")
    channel: str = "phone"
    message: str


class SwitchExecuteIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    action: str = Field(description="open_branch|close_branch|shed_auxiliary|start_genset|transfer_to_genset|restore_auxiliary")
    branch_code: str | None = None
    permit_no: str = Field(description="关联许可编号")
    reading_stage: str = Field(default="initial", description="关联的负荷读数阶段")
    responsible: str = Field(description="操作责任人账号")
    notification_id: int | None = Field(default=None, description="关联的已发通知")
    note: str = ""


class ReviewIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    result: str = Field(description="sensor_fault|module_anomaly")
    note: str = ""


class IsolateIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    action: str = Field(default="open_branch", description="open_branch 或 close_branch")
    permit_no: str = Field(description="关联许可编号")
    reading_stage: str = Field(default="initial")
    responsible: str = Field(description="操作责任人账号")
    notification_id: int | None = None
    note: str = ""


class ReplacementIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    new_serial: str | None = None
    late: bool = False
    temporary_supply_reason: str = Field(default="replacement_late")
    temporary_supply_responsible: str | None = None
    note: str = ""


class RetestIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    insulation_pass: bool = True
    thermal_stable: bool = True
    note: str = ""


class OwnerConfirmIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    plan_code: str
    signer: str
    note: str = ""


class RestoreIn(BaseModel):
    incident_id: int | None = None
    incident_no: str | None = None
    responsible: str = Field(description="复电操作责任人账号")
    note: str = ""
