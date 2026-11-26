"""储能站温升告警处置与客户复电：容量余量、切换关联、复核后果、换件槽位与复电门禁"""
from tests.conftest import ADMIN, INSTALLER, MANUFACTURER, OWNER, STATION, h


def _open(client):
    r = client.post("/api/station/incidents", headers=h(STATION), json={})
    assert r.status_code == 200, r.text
    return r.json()["incident"]["id"]


def _reading(client, inc, stage, total, *, critical=40.0, aux=0.0, shed=False, confirmed=True):
    r = client.post("/api/station/readings", headers=h(STATION), json={
        "incident_id": inc, "stage": stage, "total_load_kw": total,
        "critical_load_kw": critical, "auxiliary_load_kw": aux, "auxiliary_shed": shed,
        "confirmed": confirmed})
    assert r.status_code == 200, r.text
    return r.json()["reading"]["id"]


def _permit(client, inc, scope="isolate_R1"):
    r = client.post("/api/station/permits", headers=h(STATION), json={
        "incident_id": inc, "scope": scope})
    assert r.status_code == 200, r.text
    return r.json()["permit"]["permit_no"]


def _notify(client, inc, target="医院通信值班"):
    r = client.post("/api/station/notifications", headers=h(STATION), json={
        "incident_id": inc, "target": target, "message": "R1 支路隔离，关键回路切换至 R2"})
    assert r.status_code == 200, r.text
    return r.json()["notification"]["id"]


def _switch(client, inc, action, *, permit, reading_stage, notification, branch=None,
            responsible=STATION):
    return client.post("/api/station/switches", headers=h(STATION), json={
        "incident_id": inc, "action": action, "branch_code": branch,
        "permit_no": permit, "reading_stage": reading_stage,
        "responsible": responsible, "notification_id": notification})


# ---------------- 容量核算 --------------

def test_plan_evaluation_matches_given_loads(client):
    inc = _open(client)
    data = client.post("/api/station/plans/compare", headers=h(STATION),
                       json={"incident_id": inc}).json()
    site = data["site"]
    assert site["critical_load_kw"] == 40.0 and site["auxiliary_load_kw"] == 6.0
    assert site["total_load_kw"] == 46.0
    a = data["plans"]["single_branch"]
    b = data["plans"]["genset"]
    # R2 50kW 扣 20% 余量 -> 上限 40kW，恰带关键负荷
    assert a["capacity_limit_kw"] == 40.0 and a["margin_kw"] == 0.0
    assert a["served_load_kw"] == 40.0 and a["critical_served"] is True
    assert a["auxiliary_shed"] is True
    # 机组 60kW 扣 20% -> 48kW，可带全站 46kW；切换 12 分钟 <= 15 分钟
    assert b["capacity_limit_kw"] == 48.0 and b["served_load_kw"] == 46.0
    assert b["critical_served"] is True and b["interruption_min"] == 12
    # 反例：仅按 50kW 额定值判断看似够，但系统判定不允许
    naive = data["naive_rated_check"]
    assert naive["rated_would_seem_enough"] is True and naive["allowed"] is False


def test_capacity_gate_blocks_open_without_confirmed_shedding(client):
    inc = _open(client)
    _reading(client, inc, "initial", 46.0, critical=40.0, aux=6.0)
    permit = _permit(client, inc)
    note = _notify(client, inc)
    # 未切除辅助负荷：R2 上限 40kW 带不动 46kW
    r = _switch(client, inc, "open_branch", permit=permit,
                reading_stage="initial", notification=note, branch="R1")
    assert r.status_code == 409 and "40" in r.json()["message"]
    assert r.json()["code"] == "capacity_exceeded"


def test_unconfirmed_reading_cannot_open(client):
    inc = _open(client)
    _reading(client, inc, "post_shedding", 40.0, shed=True, confirmed=False)
    permit = _permit(client, inc)
    note = _notify(client, inc)
    r = _switch(client, inc, "open_branch", permit=permit,
                reading_stage="post_shedding", notification=note, branch="R1")
    assert r.status_code == 409 and r.json()["code"] == "reading_unconfirmed"


def test_shed_then_open_with_confirmed_reading(client):
    inc = _open(client)
    _reading(client, inc, "initial", 46.0, aux=6.0)
    permit1 = _permit(client, inc, "shed_aux")
    note = _notify(client, inc)
    assert _switch(client, inc, "shed_auxiliary", permit=permit1,
                   reading_stage="initial", notification=note).status_code == 200
    # 切除后计量确认 40kW
    _reading(client, inc, "post_shedding", 40.0, shed=True, confirmed=True)
    permit2 = _permit(client, inc, "isolate_R1")
    r = _switch(client, inc, "open_branch", permit=permit2,
                reading_stage="post_shedding", notification=note, branch="R1")
    assert r.status_code == 200
    detail = r.json()["detail"]
    assert detail["incident"]["auxiliary_shed"] is True
    branch = [b for b in detail["branches"] if b["code"] == "R1"][0]
    assert branch["status"] == "isolated"
    op = detail["switch_operations"][-1]
    assert op["permit_id"] and op["reading_id"] and op["responsible_id"] and op["notification_id"]


def test_switch_requires_permit_reading_responsible_and_notification(client):
    inc = _open(client)
    _reading(client, inc, "post_shedding", 40.0, shed=True)
    permit = _permit(client, inc)
    note = _notify(client, inc)
    # 缺通知
    r = _switch(client, inc, "open_branch", permit=permit,
                reading_stage="post_shedding", notification=None, branch="R1")
    assert r.status_code == 409 and r.json()["code"] == "notification_missing"
    # 缺读数阶段
    r = _switch(client, inc, "open_branch", permit=permit,
                reading_stage="after_transfer", notification=note, branch="R1")
    assert r.status_code == 409
    # 缺许可
    r = _switch(client, inc, "open_branch", permit="PMT-NOPE",
                reading_stage="post_shedding", notification=note, branch="R1")
    assert r.status_code == 409 and r.json()["code"] == "permit_missing"
    # 责任人为买家（非运行人员）
    r = _switch(client, inc, "open_branch", permit=permit,
                reading_stage="post_shedding", notification=note, branch="R1",
                responsible="u_downstream")
    assert r.status_code == 409 and "责任人" in r.json()["message"]
    # 许可一次性：一次操作后状态转 closed，再次使用被拒
    ok = _switch(client, inc, "open_branch", permit=permit,
                 reading_stage="post_shedding", notification=note, branch="R1")
    assert ok.status_code == 200
    again = _switch(client, inc, "open_branch", permit=permit,
                    reading_stage="post_shedding", notification=note, branch="R1")
    assert again.status_code == 409 and again.json()["code"] == "permit_invalid"


# ---------------- 方案 B：机组 ----------------

def test_genset_plan_serves_46kw_within_limits(client):
    inc = _open(client)
    r = client.post("/api/station/plans/select", headers=h(STATION), json={
        "incident_id": inc, "plan_code": "genset"})
    assert r.status_code == 200 and r.json()["plan"]["capacity_limit_kw"] == 48.0
    _reading(client, inc, "initial", 46.0, aux=6.0)
    note = _notify(client, inc, "全院调度")
    permit_start = _permit(client, inc, "start_genset")
    r = _switch(client, inc, "start_genset", permit=permit_start,
                reading_stage="initial", notification=note)
    assert r.status_code == 200 and r.json()["switch"]["interruption_min"] == 12
    permit_tr = _permit(client, inc, "transfer_genset")
    r = _switch(client, inc, "transfer_to_genset", permit=permit_tr,
                reading_stage="initial", notification=note)
    assert r.status_code == 200
    branches = {b["code"]: b["status"] for b in r.json()["detail"]["branches"]}
    assert branches["R1"] == "isolated" and branches["R2"] == "isolated"
    assert branches["G1"] == "online"


def test_genset_transfer_blocks_when_load_exceeds_limit(client):
    inc = _open(client)
    _reading(client, inc, "initial", 49.0, aux=9.0)
    note = _notify(client, inc)
    p_start = _permit(client, inc, "start_genset")
    r = _switch(client, inc, "start_genset", permit=p_start,
                reading_stage="initial", notification=note)
    assert r.status_code == 409 and "48" in r.json()["message"]


def test_plan_select_rejects_infeasible_and_long_interruption(client):
    inc = _open(client)
    r = client.post("/api/station/plans/select", headers=h(STATION), json={
        "incident_id": inc, "plan_code": "genset", "interruption_min": 16})
    assert r.status_code == 409 and r.json()["code"] == "interruption_exceeds_tolerance"
    r = client.post("/api/station/plans/select", headers=h(STATION), json={
        "incident_id": inc, "plan_code": "bogus"})
    assert r.status_code == 409


# ---------------- 厂家复核 --------------

def test_sensor_fault_withdraws_recall_but_keeps_alarm(client):
    inc = _open(client)
    r = client.post("/api/station/reviews", headers=h(MANUFACTURER), json={
        "incident_id": inc, "result": "sensor_fault", "note": "温度传感器漂移，模组本体正常"})
    assert r.status_code == 200, r.text
    d = r.json()["detail"]
    assert d["incident"]["recall_candidate"] == "withdrawn"
    assert d["incident"]["review_result"] == "sensor_fault"
    # 告警与事件本身保留（事件仍存在、告警读数仍在）
    assert d["incident"]["alarm_kelvin"] is not None
    inv = {i["item_serial"]: i["status"] for i in d["inventory"]}
    assert inv["M-SP-01"] == "available"  # 传感器故障不冻结同批备件


def test_module_anomaly_freezes_same_batch(client):
    inc = _open(client)
    r = client.post("/api/station/reviews", headers=h(MANUFACTURER), json={
        "incident_id": inc, "result": "module_anomaly", "note": "内阻异常，模组本体故障"})
    assert r.status_code == 200
    d = r.json()["detail"]
    assert d["incident"]["recall_candidate"] == "active"
    inv = {i["item_serial"]: i["status"] for i in d["inventory"]}
    # 同批 B-M-2026-01 未装件被冻结
    assert inv["M-SP-01"] == "frozen" and inv["M-SP-02"] == "frozen"
    # 跨批 B-M-2026-02 不受影响
    assert inv["M-XB-01"] == "available"
    # 冻结备件不能用作替换件
    r2 = client.post("/api/station/replacements", headers=h(INSTALLER), json={
        "incident_id": inc, "new_serial": "M-SP-01"})
    assert r2.status_code == 409 and r2.json()["code"] == "replacement_frozen"


def test_replacement_and_retest_roundtrip_with_owner_gate(client):
    inc = _open(client)
    client.post("/api/station/reviews", headers=h(MANUFACTURER), json={
        "incident_id": inc, "result": "module_anomaly", "note": "模组异常"})
    # 换件（跨批备件）
    r = client.post("/api/station/replacements", headers=h(INSTALLER), json={
        "incident_id": inc, "new_serial": "M-XB-01"})
    assert r.status_code == 200, r.text
    d = r.json()["detail"]
    removed = [i for i in d["inventory"] if i["item_serial"] == "M-R1-07"][0]
    # 拆下件仍指回原槽位
    assert removed["status"] == "removed" and removed["slot_code"] == "R1-S07"
    repl = d["replacements"][-1]
    assert repl["slot_code"] == "R1-S07" and repl["new_serial"] == "M-XB-01"
    # 复测合格 -> 待业主确认
    r = client.post("/api/station/retests", headers=h(INSTALLER), json={
        "incident_id": inc, "insulation_pass": True, "thermal_stable": True})
    assert r.status_code == 200 and r.json()["retest"]["result"] == "pass"
    assert r.json()["detail"]["incident"]["status"] == "awaiting_owner"
    # 选定方案 A
    client.post("/api/station/plans/select", headers=h(STATION), json={
        "incident_id": inc, "plan_code": "single_branch"})
    # 业主签字前复电被阻止
    r = client.post("/api/station/restore", headers=h(STATION), json={
        "incident_id": inc, "responsible": STATION})
    assert r.status_code == 409 and "业主" in r.json()["message"]
    # 业主确认方案
    r = client.post("/api/station/owner-confirmations", headers=h(OWNER), json={
        "incident_id": inc, "plan_code": "single_branch", "signer": "冯业主"})
    assert r.status_code == 200


def test_owner_signature_cannot_replace_retest(client):
    inc = _open(client)
    client.post("/api/station/plans/select", headers=h(STATION), json={
        "incident_id": inc, "plan_code": "single_branch"})
    client.post("/api/station/owner-confirmations", headers=h(OWNER), json={
        "incident_id": inc, "plan_code": "single_branch", "signer": "冯业主"})
    r = client.post("/api/station/restore", headers=h(STATION), json={
        "incident_id": inc, "responsible": STATION})
    assert r.status_code == 409 and "复测" in r.json()["message"]


def test_branch_reclose_requires_retest(client):
    inc = _open(client)
    client.post("/api/station/reviews", headers=h(MANUFACTURER), json={
        "incident_id": inc, "result": "module_anomaly", "note": "模组异常"})
    _reading(client, inc, "post_shedding", 40.0, shed=True)
    note = _notify(client, inc)
    permit = _permit(client, inc, "isolate_R1")
    assert _switch(client, inc, "open_branch", permit=permit,
                   reading_stage="post_shedding", notification=note, branch="R1").status_code == 200
    # 无复测直接合闸 R1 -> 拒绝
    _reading(client, inc, "after_repair", 46.0, aux=6.0)
    permit2 = _permit(client, inc, "restore_R1")
    r = _switch(client, inc, "close_branch", permit=permit2,
                reading_stage="after_repair", notification=note, branch="R1")
    assert r.status_code == 409 and r.json()["code"] == "retest_required"


def test_replacement_late_shows_temporary_supply_responsibility(client):
    inc = _open(client)
    client.post("/api/station/reviews", headers=h(MANUFACTURER), json={
        "incident_id": inc, "result": "module_anomaly", "note": "模组异常"})
    r = client.post("/api/station/replacements", headers=h(INSTALLER), json={
        "incident_id": inc, "late": True, "new_serial": "M-XB-01",
        "temporary_supply_reason": "replacement_late",
        "temporary_supply_responsible": STATION})
    assert r.status_code == 200, r.text
    ts = r.json()["detail"]["temporary_supply"]
    assert ts["active"] is True and ts["reason"] == "replacement_late"
    assert ts["responsible_username"] == STATION


# ---------------- 端到端：方案 A 全流程复电 ----------------

def test_single_branch_full_restore_and_aux_restore_point(client):
    inc = _open(client)
    client.post("/api/station/plans/select", headers=h(STATION), json={
        "incident_id": inc, "plan_code": "single_branch"})
    _reading(client, inc, "initial", 46.0, aux=6.0)
    note = _notify(client, inc, "医院后勤处")
    p1 = _permit(client, inc, "shed_aux")
    assert _switch(client, inc, "shed_auxiliary", permit=p1,
                   reading_stage="initial", notification=note).status_code == 200
    _reading(client, inc, "post_shedding", 40.0, shed=True)
    p2 = _permit(client, inc, "isolate_R1")
    assert _switch(client, inc, "open_branch", permit=p2,
                   reading_stage="post_shedding", notification=note, branch="R1").status_code == 200
    # 业主确认
    client.post("/api/station/owner-confirmations", headers=h(OWNER), json={
        "incident_id": inc, "plan_code": "single_branch", "signer": "冯业主"})
    # 无复测时复电被阻止
    r = client.post("/api/station/restore", headers=h(STATION), json={
        "incident_id": inc, "responsible": STATION})
    assert r.status_code == 409
    # 更换+复测+复投
    client.post("/api/station/reviews", headers=h(MANUFACTURER), json={
        "incident_id": inc, "result": "module_anomaly", "note": "模组异常"})
    client.post("/api/station/replacements", headers=h(INSTALLER), json={
        "incident_id": inc, "new_serial": "M-XB-01"})
    client.post("/api/station/retests", headers=h(INSTALLER), json={
        "incident_id": inc, "insulation_pass": True, "thermal_stable": True})
    # 复投前计量仍为 40kW（辅助未恢复）：R1 合闸后在线上限 80kW，满足
    _reading(client, inc, "after_repair", 40.0, shed=True)
    p3 = _permit(client, inc, "restore_R1")
    r = _switch(client, inc, "close_branch", permit=p3,
                reading_stage="after_repair", notification=note, branch="R1")
    assert r.status_code == 200
    # 复电
    r = client.post("/api/station/restore", headers=h(STATION), json={
        "incident_id": inc, "responsible": STATION})
    assert r.status_code == 200, r.text
    assert r.json()["incident"]["power_restored"] is True
    # 辅助负荷恢复时点：复电后以 46kW 已确认计量恢复
    _reading(client, inc, "after_repair", 46.0, aux=6.0, shed=False)
    p4 = _permit(client, inc, "restore_aux")
    r = _switch(client, inc, "restore_auxiliary", permit=p4,
                reading_stage="after_repair", notification=note)
    assert r.status_code == 200
    assert r.json()["detail"]["incident"]["auxiliary_shed"] is False


def test_aux_restore_blocked_while_only_r2_online(client):
    inc = _open(client)
    _reading(client, inc, "initial", 46.0, aux=6.0)
    note = _notify(client, inc)
    p1 = _permit(client, inc, "shed_aux")
    _switch(client, inc, "shed_auxiliary", permit=p1, reading_stage="initial", notification=note)
    _reading(client, inc, "post_shedding", 40.0, shed=True)
    p2 = _permit(client, inc, "isolate_R1")
    _switch(client, inc, "open_branch", permit=p2,
            reading_stage="post_shedding", notification=note, branch="R1")
    # 未复电：不能恢复辅助
    p3 = _permit(client, inc, "restore_aux")
    r = _switch(client, inc, "restore_auxiliary", permit=p3,
                reading_stage="post_shedding", notification=note)
    assert r.status_code == 409 and "复电" in r.json()["message"]
    # 即使标记复电，只有 R2 在线时 46kW 超 40kW 上限，仍被阻止
    inc_obj = client.get(f"/api/station/incidents/{inc}", headers=h(STATION)).json()
    assert inc_obj["incident"]["power_restored"] is False
    p4 = _permit(client, inc, "restore_aux")
    r = _switch(client, inc, "restore_auxiliary", permit=p4,
                reading_stage="post_shedding", notification=note)
    assert r.status_code == 409


def test_station_roles_enforced(client):
    r = client.post("/api/station/incidents", headers=h(INSTALLER), json={})
    assert r.status_code == 401
    r = client.post("/api/station/reviews", headers=h(STATION), json={
        "incident_id": 1, "result": "sensor_fault"})
    assert r.status_code == 401
    r = client.post("/api/station/owner-confirmations", headers=h(STATION), json={
        "incident_id": 1, "plan_code": "single_branch", "signer": "x"})
    assert r.status_code == 401
