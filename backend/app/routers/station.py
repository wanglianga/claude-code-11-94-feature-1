from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..deps import get_current_user, require_roles
from ..schemas import (
    IncidentOpenIn,
    IsolateIn,
    NotificationIn,
    OwnerConfirmIn,
    PermitIn,
    PermitRevokeIn,
    PlanCompareIn,
    PlanSelectIn,
    ReadingIn,
    ReplacementIn,
    RestoreIn,
    RetestIn,
    ReviewIn,
    SwitchExecuteIn,
)
from ..services import station

router = APIRouter(prefix="/api/station", tags=["station"])

STATION_OPS = ("station_ops", "admin")
FIELD_OPS = ("station_ops", "installer", "admin")


def _inc(db: Session, incident_id: int | None, incident_no: str | None) -> models.StationIncident:
    return station.resolve_incident(db, incident_id, incident_no)


@router.get("/overview")
def overview(db: Session = Depends(get_db), _: models.User = Depends(get_current_user)):
    sites = db.scalars(select(models.StationSite).order_by(models.StationSite.id)).all()
    data = []
    for site in sites:
        data.append({
            "site_no": site.site_no, "name": site.name,
            "critical_load_kw": site.critical_load_kw,
            "auxiliary_load_kw": site.auxiliary_load_kw,
            "headroom_ratio": site.headroom_ratio,
            "critical_tolerance_min": site.critical_tolerance_min,
            "branches": [station.branch_out(b) for b in station.get_branches(db, site.id)],
        })
    incidents = db.scalars(select(models.StationIncident).order_by(models.StationIncident.id)).all()
    return {"sites": data, "incidents": [station.incident_summary(db, i) for i in incidents]}


@router.post("/incidents")
def open_incident(body: IncidentOpenIn, db: Session = Depends(get_db),
                  user: models.User = Depends(require_roles(*STATION_OPS))):
    """站方记录告警与支路拓扑。"""
    inc = station.open_incident(
        db, user=user, site_no=body.site_no, branch_code=body.branch_code,
        module_serial=body.module_serial, slot_code=body.slot_code,
        alarm_kelvin=body.alarm_kelvin, alarm_source=body.alarm_source,
        topology_note=body.topology_note,
    )
    db.commit()
    return {"ok": True, "incident": station.incident_summary(db, inc),
            "detail": station.incident_detail(db, inc)}


@router.get("/incidents")
def list_incidents(db: Session = Depends(get_db), _: models.User = Depends(get_current_user)):
    rows = db.scalars(select(models.StationIncident).order_by(models.StationIncident.id)).all()
    return [station.incident_summary(db, i) for i in rows]


@router.get("/incidents/{incident_id}")
def incident_detail(incident_id: int, db: Session = Depends(get_db),
                    _: models.User = Depends(get_current_user)):
    inc = _inc(db, incident_id, None)
    return station.incident_detail(db, inc)


@router.post("/plans/compare")
def compare_plans(body: PlanCompareIn | None = None, db: Session = Depends(get_db),
                  _: models.User = Depends(get_current_user)):
    """两种供电方式的容量核算对比（不改变状态）。"""
    inc = _inc(db, body.incident_id if body else None, body.incident_no if body else None)
    return station.evaluate_plans(db, inc)


@router.post("/plans/select")
def select_plan(body: PlanSelectIn, db: Session = Depends(get_db),
                user: models.User = Depends(require_roles(*STATION_OPS))):
    inc = _inc(db, body.incident_id, body.incident_no)
    plan = station.select_plan(
        db, user=user, incident=inc, plan_code=body.plan_code,
        interruption_min=body.interruption_min, note=body.note,
    )
    db.commit()
    return {"ok": True, "plan": {
        "id": plan.id, "plan_code": plan.plan_code, "capacity_limit_kw": plan.capacity_limit_kw,
        "served_load_kw": plan.served_load_kw, "interruption_min": plan.interruption_min,
    }}


@router.post("/readings")
def record_reading(body: ReadingIn, db: Session = Depends(get_db),
                   user: models.User = Depends(require_roles(*FIELD_OPS, "safety"))):
    inc = _inc(db, body.incident_id, body.incident_no)
    reading = station.record_reading(
        db, user=user, incident=inc, stage=body.stage,
        total_load_kw=body.total_load_kw, critical_load_kw=body.critical_load_kw,
        auxiliary_load_kw=body.auxiliary_load_kw, auxiliary_shed=body.auxiliary_shed,
        confirmed=body.confirmed, note=body.note,
    )
    db.commit()
    return {"ok": True, "reading": station.reading_out(reading)}


@router.post("/permits")
def issue_permit(body: PermitIn, db: Session = Depends(get_db),
                 user: models.User = Depends(require_roles(*STATION_OPS))):
    inc = _inc(db, body.incident_id, body.incident_no)
    permit = station.issue_permit(
        db, user=user, incident=inc, permit_no=body.permit_no, scope=body.scope, note=body.note,
    )
    db.commit()
    return {"ok": True, "permit": {"id": permit.id, "permit_no": permit.permit_no,
                                    "scope": permit.scope, "status": permit.status}}


@router.post("/permits/revoke")
def revoke_permit(body: PermitRevokeIn, db: Session = Depends(get_db),
                  user: models.User = Depends(require_roles(*STATION_OPS))):
    permit = station.revoke_permit(db, user=user, permit_id=body.permit_id, reason=body.reason)
    db.commit()
    return {"ok": True, "permit": {"id": permit.id, "status": permit.status}}


@router.post("/notifications")
def notify(body: NotificationIn, db: Session = Depends(get_db),
           user: models.User = Depends(require_roles(*STATION_OPS))):
    inc = _inc(db, body.incident_id, body.incident_no)
    note = station.record_notification(
        db, user=user, incident=inc, target=body.target, channel=body.channel,
        message=body.message,
    )
    db.commit()
    return {"ok": True, "notification": {"id": note.id, "target": note.target}}


@router.post("/switches")
def execute_switch(body: SwitchExecuteIn, db: Session = Depends(get_db),
                   user: models.User = Depends(require_roles(*FIELD_OPS))):
    """切换操作：必须关联许可、已确认读数、责任人、已发通知。"""
    inc = _inc(db, body.incident_id, body.incident_no)
    op = station.transition_branch(
        db, user=user, incident=inc, action=body.action, branch_code=body.branch_code,
        permit_no=body.permit_no, reading_stage=body.reading_stage,
        responsible=body.responsible, notification_id=body.notification_id, note=body.note,
    )
    db.commit()
    return {"ok": True, "switch": {
        "id": op.id, "action": op.action, "branch_code": op.branch_code,
        "permit_id": op.permit_id, "reading_id": op.reading_id,
        "responsible_id": op.responsible_id, "notification_id": op.notification_id,
        "interruption_min": op.interruption_min,
    }, "detail": station.incident_detail(db, inc)}


@router.post("/incidents/{incident_id}/isolate")
def isolate_branch(incident_id: int, body: IsolateIn, db: Session = Depends(get_db),
                   user: models.User = Depends(require_roles(*FIELD_OPS))):
    """安装人员隔离/复投告警支路（同一套许可与读数门禁）。"""
    inc = _inc(db, incident_id, None)
    op = station.transition_branch(
        db, user=user, incident=inc, action=body.action, branch_code=inc.branch_code,
        permit_no=body.permit_no, reading_stage=body.reading_stage,
        responsible=body.responsible, notification_id=body.notification_id, note=body.note,
    )
    db.commit()
    return {"ok": True, "switch": {"id": op.id, "action": op.action,
                                    "branch_code": op.branch_code}, "detail": station.incident_detail(db, inc)}


@router.post("/reviews")
def review(body: ReviewIn, db: Session = Depends(get_db),
           user: models.User = Depends(require_roles("manufacturer", "admin"))):
    """厂家复核：传感器故障撤回召回候选但保留告警；确认模组异常时冻结同批未装件。"""
    inc = _inc(db, body.incident_id, body.incident_no)
    station.review_module(db, user=user, incident=inc, result=body.result, note=body.note)
    db.commit()
    return {"ok": True, "detail": station.incident_detail(db, inc)}


@router.post("/replacements")
def replace(body: ReplacementIn, db: Session = Depends(get_db),
            user: models.User = Depends(require_roles(*FIELD_OPS))):
    """安装人员更换模组；替换件迟到时显示临时供电责任。"""
    inc = _inc(db, body.incident_id, body.incident_no)
    rec = station.replace_module(
        db, user=user, incident=inc, new_serial=body.new_serial, late=body.late,
        temporary_supply_reason=body.temporary_supply_reason,
        temporary_supply_responsible=body.temporary_supply_responsible, note=body.note,
    )
    db.commit()
    return {"ok": True, "replacement": {
        "id": rec.id, "removed_serial": rec.removed_serial, "slot_code": rec.slot_code,
        "new_serial": rec.new_serial, "status": rec.status,
    }, "detail": station.incident_detail(db, inc)}


@router.post("/retests")
def retest(body: RetestIn, db: Session = Depends(get_db),
           user: models.User = Depends(require_roles(*FIELD_OPS, "safety"))):
    """工程复测（唯一可解除复电门禁的工程证据）。"""
    inc = _inc(db, body.incident_id, body.incident_no)
    rec = station.submit_retest(
        db, user=user, incident=inc, insulation_pass=body.insulation_pass,
        thermal_stable=body.thermal_stable, note=body.note,
    )
    db.commit()
    return {"ok": True, "retest": {"id": rec.id, "result": rec.result,
                                    "module_serial": rec.module_serial},
            "detail": station.incident_detail(db, inc)}


@router.post("/owner-confirmations")
def owner_confirm(body: OwnerConfirmIn, db: Session = Depends(get_db),
                  user: models.User = Depends(require_roles("owner", "admin"))):
    inc = _inc(db, body.incident_id, body.incident_no)
    conf = station.owner_confirm(
        db, user=user, incident=inc, plan_code=body.plan_code, signer=body.signer, note=body.note,
    )
    db.commit()
    return {"ok": True, "confirmation": {"id": conf.id, "plan_code": conf.plan_code,
                                          "signer": conf.signer}}


@router.post("/restore")
def restore(body: RestoreIn, db: Session = Depends(get_db),
            user: models.User = Depends(require_roles(*STATION_OPS))):
    """客户复电：需复测合格 + 业主确认 + 方案切换完成。"""
    inc = _inc(db, body.incident_id, body.incident_no)
    station.restore_power(db, user=user, incident=inc, responsible=body.responsible, note=body.note)
    db.commit()
    return {"ok": True, "incident": station.incident_summary(db, inc),
            "detail": station.incident_detail(db, inc)}
