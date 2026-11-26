"""储能站温升告警处置与客户复电 —— 命令行演示。

    DATABASE_URL=postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/battery_demo \
    .venv/bin/python demo_station.py

用题目给定的负荷（关键 40kW + 辅助 6kW = 46kW）核对两种供电方式：
方案 A 隔离 R1、切除 6kW，R2 带 40kW；方案 B 停开两条电池支路切至 60kW 机组带 46kW。
"""
from sqlalchemy import select

from app import models
from app.database import Base, SessionLocal, engine
from app.seed import seed
from app.services import station


def _user(db, username):
    return db.scalar(select(models.User).where(models.User.username == username))


def main():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    seed(db)

    ops = _user(db, "u_station")
    mfr = _user(db, "u_manufacturer")
    installer = _user(db, "u_installer")
    owner = _user(db, "u_owner")

    inc = station.open_incident(
        db, user=ops, site_no="S1", branch_code="R1", module_serial="M-R1-07",
        slot_code="R1-S07", alarm_kelvin=78.5, alarm_source="BMS-ALM-2026-001",
        topology_note="R1、R2 为两条可分别断开的直流支路；G1 为 60kW 备用柴油机组",
    )
    print("=" * 78)
    print(f"告警事件 {inc.incident_no}：{inc.branch_code} 支路模组 {inc.module_serial} "
          f"温升 {inc.alarm_kelvin}K")

    evaluation = station.evaluate_plans(db, inc)
    site = evaluation["site"]
    print(f"\n站内负荷：关键 {site['critical_load_kw']}kW + 辅助 {site['auxiliary_load_kw']}kW "
          f"= {site['total_load_kw']}kW；每支路保留 {int(site['headroom_ratio'] * 100)}% 余量")
    for code in ("single_branch", "genset"):
        p = evaluation["plans"][code]
        print(f"\n方案 {code}: 承载 {p['served_load_kw']}kW / 上限 {p['capacity_limit_kw']}kW "
              f"-> 关键负荷持续满足：{'是' if p['critical_served'] else '否'}")
        print(f"  辅助负荷：{'切除，复电后恢复' if p['auxiliary_shed'] else '随全站一并供电'}")
        print(f"  切换中断：{p['interruption_min']} 分钟（关键回路可承受 "
              f"{site['critical_tolerance_min']} 分钟）")
        print(f"  燃油影响：{p['fuel_impact']}")
    naive = evaluation["naive_rated_check"]
    print(f"\n反例：仅按 R2 额定 {naive['rated_kw']}kW 判断 → 看似够带 {naive['would_serve_kw']}kW，"
          f"但允许合闸={naive['allowed']}（{naive['reason']}）")

    # ---- 方案 A 实际执行（通过服务层）----
    station.select_plan(db, user=ops, incident=inc, plan_code="single_branch",
                        interruption_min=None, note="优先保关键回路，切除 6kW 辅助负荷")
    r_initial = station.record_reading(
        db, user=ops, incident=inc, stage="initial", total_load_kw=46.0,
        critical_load_kw=40.0, auxiliary_load_kw=6.0, auxiliary_shed=False,
        confirmed=True, note="处置前全站 46kW")
    note = station.record_notification(
        db, user=ops, incident=inc, target="医院通信值班",
        channel="phone", message="R1 支路温升告警，拟隔离 R1 并切除 6kW 辅助负荷")
    permit = station.issue_permit(db, user=ops, incident=inc, permit_no="", scope="shed_aux", note="")
    station.transition_branch(
        db, user=ops, incident=inc, action="shed_auxiliary", branch_code=None,
        permit_no=permit.permit_no, reading_stage="initial", responsible="u_station",
        notification_id=note.id, note="切除可延后恢复的辅助负荷",
    )
    r_post = station.record_reading(
        db, user=ops, incident=inc, stage="post_shedding", total_load_kw=40.0,
        critical_load_kw=40.0, auxiliary_load_kw=0.0, auxiliary_shed=True,
        confirmed=True, note="切除 6kW 后实测 40kW，恰在 R2 上限")
    permit2 = station.issue_permit(db, user=ops, incident=inc, permit_no="", scope="isolate_R1", note="")
    station.transition_branch(
        db, user=ops, incident=inc, action="open_branch", branch_code="R1",
        permit_no=permit2.permit_no, reading_stage="post_shedding", responsible="u_station",
        notification_id=note.id, note="R2 带关键负荷 40kW",
    )
    print("\n方案 A 执行：已切除辅助负荷并隔离 R1；"
          f"post_shedding 计量 {r_post.total_load_kw}kW（初始 {r_initial.total_load_kw}kW）")

    # ---- 厂家复核：确认模组异常，冻结同批，更换跨批件并复测 ----
    station.review_module(db, user=mfr, incident=inc, result="module_anomaly",
                          note="内阻异常，确认为模组本体故障")
    station.replace_module(db, user=installer, incident=inc, new_serial="M-XB-01",
                           late=False, temporary_supply_reason="", temporary_supply_responsible=None,
                           note="拆下件保留槽位 R1-S07")
    retest = station.submit_retest(db, user=installer, incident=inc, insulation_pass=True,
                                    thermal_stable=True, note="更换后绝缘与温升复测合格")
    station.owner_confirm(db, user=owner, incident=inc, plan_code="single_branch",
                          signer="冯业主", note="同意先保关键负荷的供电方案")
    r_repair = station.record_reading(
        db, user=ops, incident=inc, stage="after_repair", total_load_kw=40.0,
        critical_load_kw=40.0, auxiliary_load_kw=0.0, auxiliary_shed=True,
        confirmed=True, note="复投前仍为关键负荷")
    permit3 = station.issue_permit(db, user=ops, incident=inc, permit_no="", scope="restore_R1", note="")
    station.transition_branch(
        db, user=ops, incident=inc, action="close_branch", branch_code="R1",
        permit_no=permit3.permit_no, reading_stage="after_repair", responsible="u_station",
        notification_id=note.id, note="复测合格后 R1 复投",
    )
    station.restore_power(db, user=ops, incident=inc, responsible="u_station", note="方案 A 复电完成")

    detail = station.incident_detail(db, inc)
    print(f"厂家复核：{detail['incident']['review_result']}；同批未装件状态 "
          f"{[i['item_serial'] + ':' + i['status'] for i in detail['inventory'] if i['batch_no'] == detail['incident_batch_no']]}")
    removed = [i for i in detail["inventory"] if i["item_serial"] == "M-R1-07"][0]
    print(f"拆下件：{removed['item_serial']} 状态 {removed['status']}，仍指回槽位 {removed['slot_code']}")
    print(f"工程复测：{retest.result}（模组 {retest.module_serial}，客户签字不替代复测）")
    print(f"复电：power_restored={detail['incident']['power_restored']}，"
          f"辅助负荷已切除={detail['incident']['auxiliary_shed']}")
    print("=" * 78)

    db.rollback()
    db.close()


if __name__ == "__main__":
    main()
