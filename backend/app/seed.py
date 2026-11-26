"""初始化种子数据：角色账号、检测设备、样例批次 L-7（P-1~P-4）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .enums import PackStatus
from .services import receiving, safety
from .services.errors import BusinessRuleError

SEED_USERS = [
    ("u_receiver", "王接收", "receiver", "收货一班"),
    ("u_dismantler", "李拆解", "dismantler", "拆解一班"),
    ("u_dismantler2", "赵拆解", "dismantler", "拆解二班"),
    ("u_safety", "陈安全", "safety", "安全工程组"),
    ("u_warehouse", "孙仓储", "warehouse", "仓储班"),
    ("u_downstream", "周买家", "downstream", "华东储能公司"),
    ("u_admin", "管理员", "admin", "中心管理组"),
    # 储能站温升告警处置与客户复电
    ("u_station", "钱值班", "station_ops", "储能站运行班"),
    ("u_manufacturer", "吴厂家", "manufacturer", "电芯厂质量部"),
    ("u_installer", "郑安装", "installer", "现场安装队"),
    ("u_owner", "冯业主", "owner", "医院后勤处"),
]

# 站点默认参数（题目给定）：总负荷 46kW = 关键 40kW + 辅助 6kW；余量 20%
STATION_SITE = {
    "site_no": "S1", "name": "医院侧储能站 S1",
    "critical_load_kw": 40.0, "auxiliary_load_kw": 6.0,
    "headroom_ratio": 0.20, "critical_tolerance_min": 15,
}
STATION_BRANCHES = [
    # code, kind, rated_kw, headroom, status, start_delay_min
    ("R1", "battery", 50.0, 0.20, "connected", 0),
    ("R2", "battery", 50.0, 0.20, "connected", 0),
    ("G1", "genset", 60.0, 0.20, "standby", 12),
]
STATION_INVENTORY = [
    # item_serial, batch_no, status, slot
    ("M-R1-07", "B-M-2026-01", "installed", "R1-S07"),  # 告警模组
    ("M-SP-01", "B-M-2026-01", "available", None),      # 同批备件（异常时会被冻结）
    ("M-SP-02", "B-M-2026-01", "available", None),      # 同批备件
    ("M-SP-03", "B-M-2026-01", "available", None),      # 同批备件
    ("M-XB-01", "B-M-2026-02", "available", None),      # 跨批替换件（迟到后可安装）
]


def _seed_station(db: Session) -> None:
    """站点、支路与同批库存（幂等，重复启动不重复建）。"""
    site = db.scalar(select(models.StationSite).where(
        models.StationSite.site_no == STATION_SITE["site_no"]))
    if not site:
        site = models.StationSite(**STATION_SITE)
        db.add(site)
        db.flush()
    for code, kind, rated, headroom, status, delay in STATION_BRANCHES:
        b = db.scalar(select(models.StationBranch).where(
            models.StationBranch.site_id == site.id,
            models.StationBranch.code == code))
        if not b:
            db.add(models.StationBranch(
                site_id=site.id, code=code, kind=kind, rated_kw=rated,
                headroom_ratio=headroom, status=status, start_delay_min=delay,
            ))
    db.flush()
    for serial, batch_no, status, slot in STATION_INVENTORY:
        item = db.scalar(select(models.StationInventoryItem).where(
            models.StationInventoryItem.item_serial == serial))
        if not item:
            db.add(models.StationInventoryItem(
                item_serial=serial, batch_no=batch_no, site_id=site.id,
                status=status, slot_code=slot,
            ))
    db.flush()



def seed(db: Session) -> dict:
    created = {"users": 0, "devices": 0, "batch": None, "packs": []}
    user_map: dict[str, models.User] = {}
    for username, display_name, role, team in SEED_USERS:
        u = db.scalar(select(models.User).where(models.User.username == username))
        if not u:
            u = models.User(username=username, display_name=display_name, role=role, team=team)
            db.add(u)
            created["users"] += 1
        user_map[username] = u
    db.flush()

    now = datetime.now(timezone.utc)
    dev_ok = db.scalar(select(models.Device).where(models.Device.device_no == "DEV-OK"))
    if not dev_ok:
        dev_ok = models.Device(device_no="DEV-OK", name="绝缘/BMS 综合检测台 A",
                               calibrated_until=now + timedelta(days=365))
        db.add(dev_ok)
        created["devices"] += 1
    dev_exp = db.scalar(select(models.Device).where(models.Device.device_no == "DEV-EXPIRED"))
    if not dev_exp:
        dev_exp = models.Device(device_no="DEV-EXPIRED", name="旧检测台 B（校准过期）",
                                calibrated_until=now - timedelta(days=30))
        db.add(dev_exp)
        created["devices"] += 1
    db.flush()

    if db.scalar(select(models.Batch).where(models.Batch.batch_no == "L-7")):
        _seed_station(db)
        db.commit()
        created["batch"] = "L-7 已存在，跳过场景播种"
        return created

    _seed_station(db)

    receiver = user_map["u_receiver"]
    common = dict(batch_no="L-7", oem="远景车企", source_vehicle="车辆 VIN-L7-2026",
                  scan_payload="scanner-v1")
    # P-1：碰撞记录且未复检
    p1, _, _ = receiving.receive_pack(
        db, user=receiver, serial_no="P-1",
        quarantine_slot="Q-A-01", responsible_team="收货一班",
        events=[{"event_type": "collision", "description": "运输途中右侧碰撞",
                 "source_doc": "COL-2026-001", "case_closed": False}],
        **common,
    )
    # P-2~P-4：身份链完整、无共同热事件
    for idx, slot in enumerate(("Q-A-02", "Q-A-03", "Q-A-04"), start=2):
        receiving.receive_pack(
            db, user=receiver, serial_no=f"P-{idx}",
            quarantine_slot=slot, responsible_team="收货一班", events=[], **common,
        )
    db.flush()

    # P-2~P-4 检测合格（合格设备、绝缘通过、BMS 正常）
    for serial in ("P-2", "P-3", "P-4"):
        pack = db.scalar(select(models.Pack).where(models.Pack.serial_no == serial))
        rec = models.InspectionRecord(
            pack_id=pack.id, device_id=dev_ok.id, is_reinspection=False,
            insulation_pass=True, bms_reading_ok=True, result="pass",
            inspector_id=user_map["u_safety"].id, note="出厂初检合格",
        )
        db.add(rec)
        pack.status = PackStatus.pending_approval.value
    _seed_station(db)
    db.commit()

    created["batch"] = "L-7"
    created["packs"] = ["P-1", "P-2", "P-3", "P-4"]
    return created
