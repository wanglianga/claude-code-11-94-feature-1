export const PACK_STATUS = {
  received: '接收',
  quarantined: '隔离',
  dismantling: '拆解',
  pending_inspection: '待检',
  pending_approval: '待审批',
  reusable: '可复用',
  pending_recycle: '待回收',
  outbound: '已出库',
}

export const APPROVAL_STATUS = { active: '有效', voided: '已失效', superseded: '已替代' }
export const DECISION = { echelon: '梯次利用', recycle: '回收', reinspect: '退回补检' }
export const PICKING_STATUS = { waiting: '待拣货', corrected: '已更正', picked: '已拣货', cancelled: '已取消' }
export const OUTBOUND_STATUS = {
  created: '已建单', notified: '已通知买家', shipped: '已装车',
  rejected: '买家拒收', recalled: '召回', returned: '退运', signed: '已签收',
}
export const MODULE_STATUS = {
  linked: '已建立父子关系', quarantine_review: '隔离待核', reusable: '可复用',
  pending_recycle: '待回收', outbound: '已出库', rejected_returned: '拒收退回待复核',
}
export const EVENT_TYPE = { collision: '碰撞', water: '浸水', thermal: '热事件' }
export const WO_STATUS = {
  created: '已创建', in_progress: '进行中', pending_verification: '待核（挂起）', completed: '已完成',
}

export function tagClass(status) {
  if (['quarantined', 'voided', 'corrected', 'rejected', 'fail', 'pending_verification'].includes(status)) return 'red'
  if (['reusable', 'picked', 'signed', 'pass', 'completed', 'linked'].includes(status)) return 'green'
  if (['pending_approval', 'pending_inspection', 'waiting', 'notified', 'created', 'dismantling', 'received', 'in_progress'].includes(status)) return 'amber'
  if (['outbound', 'shipped', 'recalled', 'returned', 'closed'].includes(status)) return 'gray'
  return ''
}

// 储能站温升告警处置
export const INCIDENT_STATUS = {
  alarming: '已记录告警/拓扑',
  reviewing: '厂家复核中',
  isolating: '隔离异常支路',
  replacing: '更换模组中',
  retesting: '更换后复测',
  awaiting_owner: '待业主确认',
  restored: '已恢复供电',
  closed: '已闭环',
}
export const BRANCH_STATUS = {
  connected: '在线带载', isolated: '已断开隔离', standby: '备用待启', online: '已启动带载',
}
export const BRANCH_KIND = { battery: '直流电池支路', genset: '备用柴油机组' }
export const REVIEW_RESULT = {
  pending: '待复核', sensor_fault: '传感器故障', module_anomaly: '确认模组异常',
}
export const RECALL_CANDIDATE = { none: '无', active: '召回候选保留', withdrawn: '召回候选已撤回' }
export const READING_STAGE = {
  initial: '处置前', post_shedding: '切除辅助后', after_transfer: '切至机组后', after_repair: '复投后',
}
export const SWITCH_ACTION = {
  open_branch: '断开支路', close_branch: '合闸支路', shed_auxiliary: '切除辅助负荷',
  start_genset: '启动机组', transfer_to_genset: '切至机组', restore_auxiliary: '恢复辅助负荷',
}
export const PERMIT_STATUS = { issued: '已签发', closed: '已关闭', revoked: '已撤回' }
export const INVENTORY_STATUS = {
  available: '同批可用', frozen: '同批冻结', installed: '已安装', removed: '已拆下', late: '替换件迟到',
}
export const PLAN_CODE = { single_branch: '方案A 单支路(R2)', genset: '方案B 备用机组' }
