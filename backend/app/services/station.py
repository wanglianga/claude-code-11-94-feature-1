"""储能站温升告警处置与客户复电服务。

处置链路：站方记录告警与支路拓扑 → 厂家复核模组 → 安装人员隔离/更换/复测 →
业主确认供电方案 → 切换操作（关联许可、负荷读数、责任人、已发通知）→ 复电。

硬性约束：
- 单支路承载上限 = 额定功率 × (1 - 20%)，任何方案不得突破；
- 合闸/隔离前必须有“已确认”的实时计量证明负荷已降到上限以内；
- 更换后必须完成工程复测，业主签字不能替代复测。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..enums import (
    BranchKind,
    BranchStatus,
    InventoryStatus,
    RecallCandidateStatus,
    ReadingStage,
    ReviewResult,
    StationIncidentStatus,
    SwitchAction,
    SwitchStatus,
    TemporarySupplyReason,
    PermitStatus,
)
from . import audit
from .errors import BusinessRuleError, NotFoundError

EPS = 1e-6


# ---------------- 基础读取 --------------

def get_site(db: Session, site_no: str) -> models.StationSite:
    site = db.scalar(select(models.StationSite).where(models.StationSite.site_no == site_no))
    if not site:
        raise NotFoundError(f"站点 {site_no} 不存在")
    return site


def get_branches(db: Session, site_id: int) -> list[models.StationBranch]:
    return list(db.scalars(
        select(models.StationBranch).where(models.StationBranch.site_id == site_id)
        .order_by(models.StationBranch.id)
    ).all())


def get_branch(db: Session, site_id: int, code: str) -> models.StationBranch:
    b = db.scalar(
        select(models.StationBranch).where(
            models.StationBranch.site_id == site_id,
            models.StationBranch.code == code,
        )
    )
    if not b:
        raise NotFoundError(f"支路 {code} 不存在")
    return b


def resolve_incident(db: Session, incident_id: int | None, incident_no: str | None) -> models.StationIncident:
    if incident_id is not None:
        inc = db.get(models.StationIncident, incident_id)
    elif incident_no:
        inc = db.scalar(select(models.StationIncident).where(
            models.StationIncident.incident_no == incident_no))
    else:
        inc = db.scalar(select(models.StationIncident).order_by(models.StationIncident.id))
    if not inc:
        raise NotFoundError("告警事件不存在，请先由站方记录告警与支路拓扑")
    return inc


def _capacity(branch: models.StationBranch) -> float:
    return round(branch.rated_kw * (1 - branch.headroom_ratio), 4)


def _connected_battery_capacity(db: Session, site_id: int, exclude: set[str] | None = None) -> float:
    exclude = exclude or set()
    total = 0.0
    for b in get_branches(db, site_id):
        if b.kind == BranchKind.battery.value and b.status == BranchStatus.connected.value \
                and b.code not in exclude:
            total += _capacity(b)
    return round(total, 4)


def _genset(db: Session, site_id: int) -> models.StationBranch | None:
    for b in get_branches(db, site_id):
        if b.kind == BranchKind.genset.value:
            return b
    return None


def _genset_online(db: Session, site_id: int) -> bool:
    g = _genset(db, site_id)
    return bool(g and g.status == BranchStatus.online.value)


def _latest_reading(db: Session, incident_id: int, stage: str) -> models.StationReading | None:
    return db.scalar(
        select(models.StationReading).where(
            models.StationReading.incident_id == incident_id,
            models.StationReading.stage == stage,
        ).order_by(models.StationReading.id.desc())
    )


def _require_reading(db: Session, incident_id: int, stage: str) -> models.StationReading:
    r = _latest_reading(db, incident_id, stage)
    if not r:
        raise BusinessRuleError(f"缺少 {stage} 阶段的负荷计量，切换操作必须关联实时读数")
    return r


def _require_confirmed(reading: models.StationReading, what: str) -> None:
    if not reading.confirmed:
        raise BusinessRuleError(
            f"{what}被拒绝：{reading.stage} 阶段计量 {reading.total_load_kw}kW 尚未确认，"
            "未确认的实时读数不能作为合闸/隔离依据",
            code="reading_unconfirmed",
        )


# ---------------- 1) 站方记录告警与支路拓扑 ----------------

def open_incident(
    db: Session, *, user: models.User, site_no: str, branch_code: str, module_serial: str,
    slot_code: str, alarm_kelvin: float | None, alarm_source: str, topology_note: str,
) -> models.StationIncident:
    site = get_site(db, site_no)
    branch = get_branch(db, site.id, branch_code)
    dup = db.scalar(select(models.StationIncident).where(
        models.StationIncident.module_serial == module_serial,
        models.StationIncident.status != StationIncidentStatus.closed.value,
    ))
    if dup:
        raise BusinessRuleError(f"模组 {module_serial} 已有未闭环告警事件 {dup.incident_no}")

    seq = (db.query(models.StationIncident).count() or 0) + 1
    incident = models.StationIncident(
        site_id=site.id,
        incident_no=f"INT-2026-{seq:03d}",
        branch_code=branch.code,
        module_serial=module_serial,
        slot_code=slot_code,
        status=StationIncidentStatus.alarming.value,
        alarm_kelvin=alarm_kelvin,
        alarm_source=alarm_source,
        topology_note=topology_note,
        recall_candidate=RecallCandidateStatus.active.value,
        review_result=ReviewResult.pending.value,
        opened_by_id=user.id,
    )
    db.add(incident)
    db.flush()

    # 告警模组在同批库存中登记为“已装件”，用于后续同批冻结与拆下件槽位回溯
    item = db.scalar(select(models.StationInventoryItem).where(
        models.StationInventoryItem.item_serial == module_serial))
    if not item:
        item = models.StationInventoryItem(
            item_serial=module_serial, batch_no=f"B-{module_serial.split('-')[0]}-2026-01",
            site_id=site.id, status=InventoryStatus.installed.value,
            slot_code=slot_code, incident_id=incident.id,
        )
        db.add(item)
    else:
        item.status = InventoryStatus.installed.value
        item.incident_id = incident.id
        item.slot_code = slot_code

    audit.log(db, user.id, "station_open_incident", "station_incident", incident.id,
              {"alarm": alarm_source, "branch": branch_code, "module": module_serial,
               "topology": topology_note})
    db.flush()
    return incident


# ---------------- 2) 方案容量核算 ----------------

def evaluate_plans(db: Session, incident: models.StationIncident) -> dict:
    """两种供电方式的容量核算；任何方案都不得突破 20% 余量上限。"""
    site = db.get(models.StationSite, incident.site_id)
    r2 = get_branch(db, site.id, "R2")
    g1 = _genset(db, site.id)
    r2_limit = _capacity(r2)
    g1_limit = _capacity(g1) if g1 else 0.0

    total = round(site.critical_load_kw + site.auxiliary_load_kw, 4)
    critical = site.critical_load_kw
    aux = site.auxiliary_load_kw

    # 方案 A：隔离 R1，切除 6kW 辅助负荷，R2 带 40kW 关键负荷
    single_served = critical
    single_ok = single_served <= r2_limit + EPS
    single = {
        "plan_code": "single_branch",
        "capacity_limit_kw": r2_limit,
        "served_load_kw": round(single_served, 4),
        "critical_served": single_ok,
        "auxiliary_shed": True,
        "auxiliary_restore_point": "更换并复测合格、R1 重新投入且 R1+R2 合计上限覆盖全站负荷后",
        "interruption_min": 0,
        "fuel_impact": "不启动机组，无燃油消耗；电池储能保持在线",
        "feasible": single_ok,
        "margin_kw": round(r2_limit - single_served, 4),
        "blocked_reason": None if single_ok else
        f"关键负荷 {critical}kW 超过 R2 上限 {r2_limit}kW",
    }

    # 方案 B：停开两条电池支路，切至 60kW 机组，继续供全站 46kW
    g1_interruption = g1.start_delay_min if g1 else 12
    g1_ok = g1 is not None and total <= g1_limit + EPS \
        and g1_interruption <= site.critical_tolerance_min
    reason = None
    if g1 is None:
        reason = "站点未配置备用机组"
    elif total > g1_limit + EPS:
        reason = f"全站负荷 {total}kW 超过机组上限 {g1_limit}kW"
    elif g1_interruption > site.critical_tolerance_min:
        reason = (f"机组切换需 {g1_interruption} 分钟，超过关键回路可承受的 "
                  f"{site.critical_tolerance_min} 分钟中断")
    genset = {
        "plan_code": "genset",
        "capacity_limit_kw": g1_limit,
        "served_load_kw": total,
        "critical_served": bool(g1_ok),
        "auxiliary_shed": False,
        "auxiliary_restore_point": "无需切除，随全站一并由机组供电",
        "interruption_min": g1_interruption,
        "fuel_impact": "机组耗油，切换期间暂时失去电池储能支撑",
        "feasible": bool(g1_ok),
        "margin_kw": round(g1_limit - total, 4),
        "blocked_reason": reason,
    }

    # 反例：只按 R2「50kW 额定值足够」合闸 —— 忽略 20% 余量，属于违规
    naive = {
        "rated_kw": r2.rated_kw,
        "would_serve_kw": total,
        "rated_would_seem_enough": r2.rated_kw >= total,
        "allowed": False,
        "reason": (f"R2 额定 {r2.rated_kw}kW 看似可带 {total}kW，但扣除 20% 余量后上限仅 "
                   f"{r2_limit}kW；未确认负荷降至 {r2_limit}kW 前不得合闸"),
    }

    return {
        "site": {
            "site_no": site.site_no, "critical_load_kw": critical,
            "auxiliary_load_kw": aux, "total_load_kw": total,
            "headroom_ratio": site.headroom_ratio,
            "critical_tolerance_min": site.critical_tolerance_min,
        },
        "plans": {"single_branch": single, "genset": genset},
        "naive_rated_check": naive,
    }


def select_plan(
    db: Session, *, user: models.User, incident: models.StationIncident,
    plan_code: str, interruption_min: int | None, note: str,
) -> models.StationSupplyPlan:
    evaluation = evaluate_plans(db, incident)
    if plan_code not in evaluation["plans"]:
        raise BusinessRuleError("plan_code 只能是 single_branch 或 genset")
    plan = evaluation["plans"][plan_code]
    site = db.get(models.StationSite, incident.site_id)
    interruption = plan["interruption_min"] if interruption_min is None else interruption_min
    if interruption_min is not None and plan_code == "single_branch":
        plan["interruption_min"] = interruption_min
    if interruption > site.critical_tolerance_min:
        raise BusinessRuleError(
            f"方案 {plan_code} 的切换中断 {interruption} 分钟超过关键回路可承受的 "
            f"{site.critical_tolerance_min} 分钟，方案不可选",
            code="interruption_exceeds_tolerance",
        )
    if not plan["feasible"]:
        raise BusinessRuleError(f"方案 {plan_code} 不可行：{plan['blocked_reason']}",
                                code="plan_infeasible")

    # 同一事件保留最新每类方案记录，选中标记唯一
    db.query(models.StationSupplyPlan).filter(
        models.StationSupplyPlan.incident_id == incident.id,
        models.StationSupplyPlan.plan_code == plan_code,
    ).delete(synchronize_session=False)
    for p in db.scalars(select(models.StationSupplyPlan).where(
            models.StationSupplyPlan.incident_id == incident.id)).all():
        p.selected = False

    record = models.StationSupplyPlan(
        incident_id=incident.id, plan_code=plan_code, selected=True,
        capacity_limit_kw=plan["capacity_limit_kw"], served_load_kw=plan["served_load_kw"],
        critical_served=plan["critical_served"], auxiliary_shed=plan["auxiliary_shed"],
        interruption_min=interruption, fuel_impact=plan["fuel_impact"], feasible=True,
    )
    db.add(record)
    incident.plan_code = plan_code
    if incident.status in (StationIncidentStatus.alarming.value, StationIncidentStatus.reviewing.value):
        incident.status = StationIncidentStatus.isolating.value
    audit.log(db, user.id, "station_select_plan", "station_incident", incident.id,
              {"plan": plan_code, "interruption_min": interruption,
               "limit_kw": plan["capacity_limit_kw"], "served_kw": plan["served_load_kw"]})
    db.flush()
    return record


# ---------------- 3) 实时计量、许可、通知 ----------------

def record_reading(
    db: Session, *, user: models.User, incident: models.StationIncident,
    stage: str, total_load_kw: float, critical_load_kw: float, auxiliary_load_kw: float,
    auxiliary_shed: bool, confirmed: bool, note: str,
) -> models.StationReading:
    valid = {s.value for s in ReadingStage}
    if stage not in valid:
        raise BusinessRuleError(f"stage 只能是 {sorted(valid)}")
    if total_load_kw < 0 or critical_load_kw < 0 or auxiliary_load_kw < 0:
        raise BusinessRuleError("负荷读数不能为负")
    reading = models.StationReading(
        incident_id=incident.id, stage=stage, total_load_kw=round(total_load_kw, 4),
        critical_load_kw=critical_load_kw, auxiliary_load_kw=auxiliary_load_kw,
        auxiliary_shed=auxiliary_shed, confirmed=confirmed, note=note,
        recorded_by_id=user.id,
    )
    db.add(reading)
    audit.log(db, user.id, "station_record_reading", "station_incident", incident.id,
              {"stage": stage, "total_kw": total_load_kw, "confirmed": confirmed})
    db.flush()
    return reading


def issue_permit(
    db: Session, *, user: models.User, incident: models.StationIncident,
    permit_no: str, scope: str, note: str,
) -> models.StationPermit:
    if not permit_no:
        seq = db.query(models.StationPermit).count() + 1
        permit_no = f"PMT-{incident.incident_no}-{seq:02d}"
    dup = db.scalar(select(models.StationPermit).where(
        models.StationPermit.permit_no == permit_no,
        models.StationPermit.status == PermitStatus.issued.value))
    if dup:
        raise BusinessRuleError(f"许可 {permit_no} 仍处于已签发状态，不能重复签发")
    permit = models.StationPermit(
        incident_id=incident.id, permit_no=permit_no, scope=scope,
        status=PermitStatus.issued.value, issued_by_id=user.id,
    )
    db.add(permit)
    audit.log(db, user.id, "station_issue_permit", "station_incident", incident.id,
              {"permit_no": permit_no, "scope": scope, "note": note})
    db.flush()
    return permit


def revoke_permit(db: Session, *, user: models.User, permit_id: int, reason: str) -> models.StationPermit:
    permit = db.get(models.StationPermit, permit_id)
    if not permit:
        raise NotFoundError("许可不存在")
    if permit.status != PermitStatus.issued.value:
        raise BusinessRuleError(f"许可当前状态 {permit.status}，不能撤回")
    permit.status = PermitStatus.revoked.value
    permit.closed_at = datetime.now(timezone.utc)
    audit.log(db, user.id, "station_revoke_permit", "station_permit", permit.id, {"reason": reason})
    db.flush()
    return permit


def record_notification(
    db: Session, *, user: models.User, incident: models.StationIncident,
    target: str, channel: str, message: str,
) -> models.StationNotification:
    if not target or not message:
        raise BusinessRuleError("通知必须填写对象与内容")
    note = models.StationNotification(
        incident_id=incident.id, target=target, channel=channel, message=message,
    )
    db.add(note)
    audit.log(db, user.id, "station_notify", "station_incident", incident.id,
              {"target": target, "channel": channel})
    db.flush()
    return note


# ---------------- 4) 切换操作 ----------------

PASSING_RETESTS = ("pass",)


def _has_passing_retest(db: Session, incident_id: int) -> models.EngineeringRetest | None:
    return db.scalar(select(models.EngineeringRetest).where(
        models.EngineeringRetest.incident_id == incident_id,
        models.EngineeringRetest.result.in_(PASSING_RETESTS)))


def _check_switch_context(
    db: Session, incident: models.StationIncident, *, permit_no: str, reading_stage: str,
    responsible: str, notification_id: int | None,
) -> tuple[models.StationPermit, models.StationReading, models.User, models.StationNotification]:
    permit = db.scalar(select(models.StationPermit).where(
        models.StationPermit.permit_no == permit_no,
        models.StationPermit.incident_id == incident.id))
    if not permit:
        raise BusinessRuleError("切换操作必须关联本事件已签发的操作许可", code="permit_missing")
    if permit.status != PermitStatus.issued.value:
        raise BusinessRuleError(f"许可 {permit_no} 状态为 {permit.status}，不能继续操作",
                                code="permit_invalid")

    reading = _require_reading(db, incident.id, reading_stage)

    resp = db.scalar(select(models.User).where(models.User.username == responsible))
    if not resp:
        raise BusinessRuleError(f"责任人 {responsible} 不存在")
    if resp.role not in ("station_ops", "installer", "admin"):
        raise BusinessRuleError("责任人必须是在岗的站点运行/安装人员")

    if notification_id is None:
        raise BusinessRuleError("切换操作必须关联一条已发通知", code="notification_missing")
    notification = db.get(models.StationNotification, notification_id)
    if not notification or notification.incident_id != incident.id:
        raise BusinessRuleError("关联通知不属于本事件", code="notification_missing")
    return permit, reading, resp, notification


def transition_branch(
    db: Session, *, user: models.User, incident: models.StationIncident,
    action: str, branch_code: str | None, permit_no: str, reading_stage: str,
    responsible: str, notification_id: int | None, note: str,
) -> models.SwitchOperation:
    if action not in {a.value for a in SwitchAction}:
        raise BusinessRuleError(f"action 只能是 {sorted(a.value for a in SwitchAction)}")
    permit, reading, resp, notification = _check_switch_context(
        db, incident, permit_no=permit_no, reading_stage=reading_stage,
        responsible=responsible, notification_id=notification_id,
    )
    site = db.get(models.StationSite, incident.site_id)
    interruption = 0
    target_branch: models.StationBranch | None = None

    if action in (SwitchAction.open_branch.value, SwitchAction.close_branch.value):
        if not branch_code:
            raise BusinessRuleError("断开/合闸支路必须指定 branch_code")
        target_branch = get_branch(db, site.id, branch_code)

    if action == SwitchAction.shed_auxiliary.value:
        if incident.auxiliary_shed:
            raise BusinessRuleError("辅助负荷已切除，无需重复操作")
        _require_confirmed(reading, "切除辅助负荷")
        incident.auxiliary_shed = True

    elif action == SwitchAction.restore_auxiliary.value:
        if not incident.power_restored:
            raise BusinessRuleError("尚处于临时供电，复电完成前不能恢复辅助负荷")
        _require_confirmed(reading, "恢复辅助负荷")
        prospective = round(reading.total_load_kw + site.auxiliary_load_kw, 4)
        capacity = _connected_battery_capacity(db, site.id)
        if _genset_online(db, site.id):
            capacity += _capacity(_genset(db, site.id))
        if prospective > capacity + EPS:
            raise BusinessRuleError(
                f"恢复辅助负荷后负荷将达 {prospective}kW，超过当前在线支路可带载上限 "
                f"{round(capacity, 4)}kW，须待 R1 复投后再恢复",
                code="aux_restore_capacity_blocked",
            )
        incident.auxiliary_shed = False

    elif action == SwitchAction.start_genset.value:
        g1 = _genset(db, site.id)
        if not g1:
            raise BusinessRuleError("站点未配置备用机组")
        _require_confirmed(reading, "启动备用机组")
        if reading.total_load_kw > _capacity(g1) + EPS:
            raise BusinessRuleError(
                f"全站负荷 {reading.total_load_kw}kW 超过机组上限 {_capacity(g1)}kW")
        g1.status = BranchStatus.online.value
        interruption = g1.start_delay_min

    elif action == SwitchAction.transfer_to_genset.value:
        g1 = _genset(db, site.id)
        if not g1:
            raise BusinessRuleError("站点未配置备用机组")
        if g1.status != BranchStatus.online.value:
            raise BusinessRuleError("切至机组前必须先启动机组并确认输出")
        _require_confirmed(reading, "停开电池支路切至机组")
        if reading.total_load_kw > _capacity(g1) + EPS:
            raise BusinessRuleError(
                f"全站负荷 {reading.total_load_kw}kW 超过机组上限 {_capacity(g1)}kW")
        interruption = g1.start_delay_min
        if interruption > site.critical_tolerance_min:
            raise BusinessRuleError(
                f"切换中断 {interruption} 分钟超过关键回路可承受的 "
                f"{site.critical_tolerance_min} 分钟")
        for b in get_branches(db, site.id):
            if b.kind == BranchKind.battery.value and b.status == BranchStatus.connected.value:
                b.status = BranchStatus.isolated.value
        if incident.status in (StationIncidentStatus.alarming.value,
                               StationIncidentStatus.reviewing.value,
                               StationIncidentStatus.awaiting_owner.value):
            incident.status = StationIncidentStatus.isolating.value

    elif action == SwitchAction.open_branch.value:
        if target_branch.status != BranchStatus.connected.value:
            raise BusinessRuleError(f"支路 {target_branch.code} 当前状态 {target_branch.status}，不能断开")
        remaining = _connected_battery_capacity(db, site.id, exclude={target_branch.code})
        genset_online = _genset_online(db, site.id)
        _require_confirmed(reading, f"隔离 {target_branch.code}")
        if not genset_online and reading.total_load_kw > remaining + EPS:
            raise BusinessRuleError(
                f"隔离 {target_branch.code} 后剩余在线支路上限仅 {remaining}kW，"
                f"实时计量为 {reading.total_load_kw}kW。"
                f"未确认负荷降至 {remaining}kW 前不得隔离该支路，也不得仅凭 "
                f"{target_branch.rated_kw}kW 额定值合闸",
                code="capacity_exceeded",
            )
        target_branch.status = BranchStatus.isolated.value
        if target_branch.code == incident.branch_code:
            if incident.status in (StationIncidentStatus.alarming.value,
                                   StationIncidentStatus.reviewing.value):
                incident.status = StationIncidentStatus.isolating.value

    elif action == SwitchAction.close_branch.value:
        if target_branch.kind != BranchKind.battery.value:
            raise BusinessRuleError("机组不经由合闸支路操作，请使用 start_genset")
        if target_branch.status != BranchStatus.isolated.value:
            raise BusinessRuleError(f"支路 {target_branch.code} 未处于断开状态")
        if target_branch.code == incident.branch_code:
            # 告警支路复投前必须完成并通过工程复测；业主签字不能替代复测
            if not _has_passing_retest(db, incident.id):
                raise BusinessRuleError(
                    "告警支路复投前必须完成并通过工程复测；业主签字不能替代复测",
                    code="retest_required",
                )
        _require_confirmed(reading, f"合闸 {target_branch.code}")
        capacity_after = _connected_battery_capacity(db, site.id) + _capacity(target_branch)
        if _genset_online(db, site.id):
            capacity_after += _capacity(_genset(db, site.id))
        if reading.total_load_kw > capacity_after + EPS:
            raise BusinessRuleError(
                f"合闸 {target_branch.code} 后在线上限 {round(capacity_after, 4)}kW，"
                f"实时计量 {reading.total_load_kw}kW 超过上限，禁止合闸",
                code="capacity_exceeded",
            )
        target_branch.status = BranchStatus.connected.value

    else:  # 防御：未知动作已在上方校验
        raise BusinessRuleError(f"未知切换动作 {action}")

    operation = models.SwitchOperation(
        incident_id=incident.id, action=action,
        branch_code=branch_code or (target_branch.code if target_branch else None),
        status=SwitchStatus.executed.value, permit_id=permit.id, reading_id=reading.id,
        responsible_id=resp.id, notification_id=notification.id,
        interruption_min=interruption, note=note, created_by_id=user.id,
        executed_at=datetime.now(timezone.utc),
    )
    db.add(operation)
    permit.status = PermitStatus.closed.value
    permit.closed_at = datetime.now(timezone.utc)
    audit.log(db, user.id, "station_switch", "station_incident", incident.id,
              {"action": action, "branch": operation.branch_code, "permit": permit.permit_no,
               "reading": reading.total_load_kw, "responsible": resp.username,
               "notification_id": notification.id})
    db.flush()
    return operation


# ---------------- 5) 厂家复核 ----------------

def review_module(
    db: Session, *, user: models.User, incident: models.StationIncident,
    result: str, note: str,
) -> models.StationIncident:
    if result not in (ReviewResult.sensor_fault.value, ReviewResult.module_anomaly.value):
        raise BusinessRuleError("result 只能是 sensor_fault 或 module_anomaly")
    incident.review_result = result
    incident.review_note = note
    if incident.status in (StationIncidentStatus.alarming.value,):
        incident.status = StationIncidentStatus.reviewing.value

    if result == ReviewResult.sensor_fault.value:
        # 判为传感器故障：撤回召回候选，但保留告警
        incident.recall_candidate = RecallCandidateStatus.withdrawn.value
        audit.log(db, user.id, "station_review_sensor_fault", "station_incident", incident.id,
                  {"note": note, "alarm_kept": True, "recall_candidate": "withdrawn"})
    else:
        # 确认模组异常：保留召回候选，冻结同批未装件
        incident.recall_candidate = RecallCandidateStatus.active.value
        batch_no = _incident_batch(db, incident)
        frozen = []
        for item in db.scalars(select(models.StationInventoryItem).where(
            models.StationInventoryItem.batch_no == batch_no,
            models.StationInventoryItem.status.in_([
                InventoryStatus.available.value, InventoryStatus.late.value,
            ]),
        )).all():
            item.status = InventoryStatus.frozen.value
            item.note = f"同批 {batch_no} 未装件冻结：模组 {incident.module_serial} 确认异常"
            frozen.append(item.item_serial)
        if incident.status in (StationIncidentStatus.alarming.value,
                               StationIncidentStatus.reviewing.value,
                               StationIncidentStatus.isolating.value):
            incident.status = StationIncidentStatus.replacing.value
        audit.log(db, user.id, "station_review_module_anomaly", "station_incident", incident.id,
                  {"note": note, "batch": batch_no, "frozen_items": frozen})
    db.flush()
    return incident


def _incident_batch(db: Session, incident: models.StationIncident) -> str:
    item = db.scalar(select(models.StationInventoryItem).where(
        models.StationInventoryItem.item_serial == incident.module_serial))
    return item.batch_no if item else "B-M-2026-01"


# ---------------- 6) 更换与复测 ----------------

def replace_module(
    db: Session, *, user: models.User, incident: models.StationIncident,
    new_serial: str | None, late: bool, temporary_supply_reason: str,
    temporary_supply_responsible: str | None, note: str,
) -> models.ModuleReplacement:
    removed = db.scalar(select(models.StationInventoryItem).where(
        models.StationInventoryItem.item_serial == incident.module_serial))
    if removed:
        removed.status = InventoryStatus.removed.value
        removed.slot_code = incident.slot_code  # 拆下件仍指回原槽位
        removed.note = f"拆下件保留槽位回溯：{incident.slot_code}"

    replacement = models.ModuleReplacement(
        incident_id=incident.id, removed_serial=incident.module_serial,
        removed_item_id=removed.id if removed else None, slot_code=incident.slot_code,
        installer_id=user.id, status="pending", note=note,
    )
    db.add(replacement)

    if late:
        incident.replacement_late = True
        incident.temporary_supply_reason = temporary_supply_reason or \
            TemporarySupplyReason.replacement_late.value
        if temporary_supply_responsible:
            resp = db.scalar(select(models.User).where(
                models.User.username == temporary_supply_responsible))
            if not resp:
                raise BusinessRuleError(f"临时供电责任人 {temporary_supply_responsible} 不存在")
            incident.temporary_supply_responsible_id = resp.id
        elif not incident.temporary_supply_responsible_id:
            incident.temporary_supply_responsible_id = user.id
        if new_serial:
            item = db.scalar(select(models.StationInventoryItem).where(
                models.StationInventoryItem.item_serial == new_serial))
            if item:
                item.status = InventoryStatus.late.value
                item.note = "替换件迟到，等待到货"
        if incident.status in (StationIncidentStatus.replacing.value,
                               StationIncidentStatus.isolating.value,
                               StationIncidentStatus.reviewing.value):
            incident.status = StationIncidentStatus.replacing.value
        audit.log(db, user.id, "station_replacement_late", "station_incident", incident.id,
                  {"reason": incident.temporary_supply_reason, "new_serial": new_serial})
        db.flush()
        return replacement

    if not new_serial:
        raise BusinessRuleError("更换完成必须登记替换件序列号")
    item = db.scalar(select(models.StationInventoryItem).where(
        models.StationInventoryItem.item_serial == new_serial))
    if not item:
        raise BusinessRuleError(f"替换件 {new_serial} 不在备件库存中")
    if item.status == InventoryStatus.frozen.value:
        raise BusinessRuleError(
            f"替换件 {new_serial} 属于被冻结的同批未装件，不得领用",
            code="replacement_frozen",
        )
    if item.status not in (InventoryStatus.available.value, InventoryStatus.late.value):
        raise BusinessRuleError(f"替换件状态为 {item.status}，不能安装")
    item.status = InventoryStatus.installed.value
    item.incident_id = incident.id
    item.slot_code = incident.slot_code
    replacement.new_serial = new_serial
    replacement.new_item_id = item.id
    replacement.status = "installed"
    replacement.installed_at = datetime.now(timezone.utc)
    incident.status = StationIncidentStatus.retesting.value
    audit.log(db, user.id, "station_replace_module", "station_incident", incident.id,
              {"removed": incident.module_serial, "slot": incident.slot_code,
               "new_serial": new_serial})
    db.flush()
    return replacement


def submit_retest(
    db: Session, *, user: models.User, incident: models.StationIncident,
    insulation_pass: bool, thermal_stable: bool, note: str,
) -> models.EngineeringRetest:
    replacement = db.scalar(select(models.ModuleReplacement).where(
        models.ModuleReplacement.incident_id == incident.id,
        models.ModuleReplacement.status == "installed"))
    module_serial = replacement.new_serial if replacement and replacement.new_serial \
        else incident.module_serial
    result = "pass" if insulation_pass and thermal_stable else "fail"
    retest = models.EngineeringRetest(
        incident_id=incident.id, insulation_pass=insulation_pass,
        thermal_stable=thermal_stable, module_serial=module_serial,
        slot_code=incident.slot_code, result=result, tester_id=user.id, note=note,
    )
    db.add(retest)
    if result == "pass":
        incident.status = StationIncidentStatus.awaiting_owner.value
    else:
        incident.status = StationIncidentStatus.retesting.value
    audit.log(db, user.id, "station_retest", "station_incident", incident.id,
              {"result": result, "module": module_serial, "insulation": insulation_pass,
               "thermal_stable": thermal_stable})
    db.flush()
    return retest


# ---------------- 7) 业主确认与复电 ----------------

def owner_confirm(
    db: Session, *, user: models.User, incident: models.StationIncident,
    plan_code: str, signer: str, note: str,
) -> models.OwnerConfirmation:
    if incident.plan_code and plan_code != incident.plan_code:
        raise BusinessRuleError(
            f"业主确认的方案 {plan_code} 与站方选定方案 {incident.plan_code} 不一致")
    if not incident.plan_code:
        raise BusinessRuleError("须先由站方选定供电方案，业主再确认")
    confirmation = models.OwnerConfirmation(
        incident_id=incident.id, plan_code=plan_code, signer=signer, note=note,
    )
    db.add(confirmation)
    audit.log(db, user.id, "station_owner_confirm", "station_incident", incident.id,
              {"plan": plan_code, "signer": signer,
               "note": "业主签字不等于工程复测"})
    db.flush()
    return confirmation


def restore_power(
    db: Session, *, user: models.User, incident: models.StationIncident,
    responsible: str, note: str,
) -> models.StationIncident:
    resp = db.scalar(select(models.User).where(models.User.username == responsible))
    if not resp or resp.role not in ("station_ops", "installer", "admin"):
        raise BusinessRuleError("复电责任人必须是在岗的站点运行/安装人员")

    blockers: list[str] = []
    if not _has_passing_retest(db, incident.id):
        blockers.append("缺少工程复测合格记录（业主签字不能代替复测）")
    confirmation = db.scalar(select(models.OwnerConfirmation).where(
        models.OwnerConfirmation.incident_id == incident.id))
    if not confirmation:
        blockers.append("缺少业主对供电方案的确认")
    plan = db.scalar(select(models.StationSupplyPlan).where(
        models.StationSupplyPlan.incident_id == incident.id,
        models.StationSupplyPlan.selected.is_(True)))
    if not plan:
        blockers.append("未选定供电方案")

    site = db.get(models.StationSite, incident.site_id)
    if plan:
        if plan.plan_code == "single_branch":
            incident_branch = get_branch(db, site.id, incident.branch_code)
            if incident_branch.status != BranchStatus.connected.value:
                blockers.append(f"告警支路 {incident.branch_code} 尚未经许可合闸复投")
            after = _latest_reading(db, incident.id, ReadingStage.after_repair.value)
            if not after or not after.confirmed:
                blockers.append("缺少已确认的合闸后计量")
            else:
                capacity = _connected_battery_capacity(db, site.id)
                if after.total_load_kw > capacity + EPS:
                    blockers.append(
                        f"合闸后计量 {after.total_load_kw}kW 超过在线支路上限 {capacity}kW")
        else:
            g1 = _genset(db, site.id)
            if not g1 or g1.status != BranchStatus.online.value:
                blockers.append("机组尚未在线带载，方案 B 未完成切换")

    if blockers:
        raise BusinessRuleError("复电被阻止：" + "；".join(blockers), code="restore_blocked")

    incident.power_restored = True
    incident.status = StationIncidentStatus.restored.value
    audit.log(db, user.id, "station_restore_power", "station_incident", incident.id,
              {"plan": plan.plan_code, "responsible": responsible, "note": note})
    db.flush()
    return incident


# ---------------- 8) 读模型 ----------------

def reading_out(r: models.StationReading) -> dict:
    return {
        "id": r.id, "stage": r.stage, "total_load_kw": r.total_load_kw,
        "critical_load_kw": r.critical_load_kw, "auxiliary_load_kw": r.auxiliary_load_kw,
        "auxiliary_shed": r.auxiliary_shed, "confirmed": r.confirmed, "note": r.note,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def branch_out(b: models.StationBranch) -> dict:
    return {
        "id": b.id, "code": b.code, "kind": b.kind, "rated_kw": b.rated_kw,
        "headroom_ratio": b.headroom_ratio, "capacity_limit_kw": _capacity(b),
        "status": b.status, "start_delay_min": b.start_delay_min,
    }


def incident_summary(db: Session, inc: models.StationIncident) -> dict:
    site = db.get(models.StationSite, inc.site_id)
    return {
        "id": inc.id, "incident_no": inc.incident_no, "site_no": site.site_no,
        "branch_code": inc.branch_code, "module_serial": inc.module_serial,
        "slot_code": inc.slot_code, "status": inc.status,
        "alarm_kelvin": inc.alarm_kelvin, "alarm_source": inc.alarm_source,
        "recall_candidate": inc.recall_candidate, "review_result": inc.review_result,
        "plan_code": inc.plan_code, "replacement_late": inc.replacement_late,
        "auxiliary_shed": inc.auxiliary_shed, "power_restored": inc.power_restored,
        "created_at": inc.created_at.isoformat() if inc.created_at else None,
    }


def incident_detail(db: Session, inc: models.StationIncident) -> dict:
    site = db.get(models.StationSite, inc.site_id)
    branches = get_branches(db, site.id)
    readings = db.scalars(select(models.StationReading).where(
        models.StationReading.incident_id == inc.id).order_by(models.StationReading.id)).all()
    permits = db.scalars(select(models.StationPermit).where(
        models.StationPermit.incident_id == inc.id).order_by(models.StationPermit.id)).all()
    notifications = db.scalars(select(models.StationNotification).where(
        models.StationNotification.incident_id == inc.id).order_by(models.StationNotification.id)).all()
    switches = db.scalars(select(models.SwitchOperation).where(
        models.SwitchOperation.incident_id == inc.id).order_by(models.SwitchOperation.id)).all()
    plans = db.scalars(select(models.StationSupplyPlan).where(
        models.StationSupplyPlan.incident_id == inc.id).order_by(models.StationSupplyPlan.id)).all()
    confirmations = db.scalars(select(models.OwnerConfirmation).where(
        models.OwnerConfirmation.incident_id == inc.id).order_by(models.OwnerConfirmation.id)).all()
    replacements = db.scalars(select(models.ModuleReplacement).where(
        models.ModuleReplacement.incident_id == inc.id).order_by(models.ModuleReplacement.id)).all()
    retests = db.scalars(select(models.EngineeringRetest).where(
        models.EngineeringRetest.incident_id == inc.id).order_by(models.EngineeringRetest.id)).all()
    inventory = db.scalars(select(models.StationInventoryItem).where(
        models.StationInventoryItem.site_id == site.id).order_by(models.StationInventoryItem.id)).all()

    temp_resp = db.get(models.User, inc.temporary_supply_responsible_id) \
        if inc.temporary_supply_responsible_id else None
    evaluation = evaluate_plans(db, inc)

    return {
        "incident": incident_summary(db, inc),
        "topology_note": inc.topology_note,
        "review_note": inc.review_note,
        "site": evaluation["site"],
        "branches": [branch_out(b) for b in branches],
        "plans_evaluation": evaluation,
        "readings": [reading_out(r) for r in readings],
        "permits": [
            {"id": p.id, "permit_no": p.permit_no, "scope": p.scope, "status": p.status,
             "issued_by_id": p.issued_by_id}
            for p in permits
        ],
        "notifications": [
            {"id": n.id, "target": n.target, "channel": n.channel, "message": n.message,
             "created_at": n.created_at.isoformat() if n.created_at else None}
            for n in notifications
        ],
        "switch_operations": [
            {"id": s.id, "action": s.action, "branch_code": s.branch_code, "status": s.status,
             "permit_id": s.permit_id, "reading_id": s.reading_id,
             "responsible_id": s.responsible_id, "notification_id": s.notification_id,
             "interruption_min": s.interruption_min,
             "executed_at": s.executed_at.isoformat() if s.executed_at else None}
            for s in switches
        ],
        "supply_plans": [
            {"id": p.id, "plan_code": p.plan_code, "selected": p.selected,
             "capacity_limit_kw": p.capacity_limit_kw, "served_load_kw": p.served_load_kw,
             "critical_served": p.critical_served, "auxiliary_shed": p.auxiliary_shed,
             "interruption_min": p.interruption_min, "fuel_impact": p.fuel_impact}
            for p in plans
        ],
        "owner_confirmations": [
            {"id": c.id, "plan_code": c.plan_code, "signer": c.signer, "note": c.note,
             "confirmed_at": c.confirmed_at.isoformat() if c.confirmed_at else None}
            for c in confirmations
        ],
        "replacements": [
            {"id": r.id, "removed_serial": r.removed_serial, "removed_item_id": r.removed_item_id,
             "slot_code": r.slot_code, "new_serial": r.new_serial, "status": r.status,
             "installer_id": r.installer_id,
             "installed_at": r.installed_at.isoformat() if r.installed_at else None}
            for r in replacements
        ],
        "retests": [
            {"id": r.id, "result": r.result, "module_serial": r.module_serial,
             "slot_code": r.slot_code, "insulation_pass": r.insulation_pass,
             "thermal_stable": r.thermal_stable, "tester_id": r.tester_id,
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in retests
        ],
        "inventory": [
            {"id": i.id, "item_serial": i.item_serial, "batch_no": i.batch_no,
             "status": i.status, "slot_code": i.slot_code, "note": i.note}
            for i in inventory
        ],
        "incident_batch_no": _incident_batch(db, inc),
        "temporary_supply": {
            "active": inc.replacement_late,
            "reason": inc.temporary_supply_reason,
            "responsible": temp_resp.display_name if temp_resp else None,
            "responsible_username": temp_resp.username if temp_resp else None,
        },
        "restore_blockers": _restore_blockers(db, inc),
    }


def _restore_blockers(db: Session, incident: models.StationIncident) -> list[str]:
    blockers: list[str] = []
    if not _has_passing_retest(db, incident.id):
        blockers.append("缺少工程复测合格记录")
    if not db.scalar(select(models.OwnerConfirmation).where(
            models.OwnerConfirmation.incident_id == incident.id)):
        blockers.append("缺少业主确认供电方案")
    if not incident.plan_code:
        blockers.append("未选定供电方案")
    if incident.power_restored:
        blockers = []
    return blockers
