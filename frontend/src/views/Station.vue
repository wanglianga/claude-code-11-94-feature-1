<template>
  <div>
    <div class="panel">
      <h2>⚡ 储能站温升告警处置与客户复电</h2>
      <p class="muted small">
        负荷：关键回路 <b>{{ site.critical_load_kw }}kW</b> + 可延后辅助 <b>{{ site.auxiliary_load_kw }}kW</b>
        = <b>{{ site.total_load_kw }}kW</b>；支路按设备规程保留 {{ pct(site.headroom_ratio) }} 容量余量。
        处置链路：站方记录告警与拓扑 → 厂家复核 → 安装人员隔离/更换/复测 → 业主确认供电方案 → 切换并复电。
      </p>
      <div class="row" v-if="incidents.length">
        <label style="margin:0">当前事件</label>
        <select v-model="selectedId" style="width:260px" @change="loadDetail">
          <option v-for="i in incidents" :key="i.id" :value="i.id">
            {{ i.incident_no }} · {{ i.branch_code }} / {{ i.module_serial }} · {{ INCIDENT_STATUS[i.status] }}
          </option>
        </select>
        <span v-if="detail" class="tag" :class="statusTag(detail.incident.status)">{{ INCIDENT_STATUS[detail.incident.status] }}</span>
        <span v-if="detail" class="tag" :class="detail.incident.power_restored ? 'green' : 'amber'">
          复电：{{ detail.incident.power_restored ? '已完成' : '未完成' }}
        </span>
        <span v-if="detail && detail.incident.auxiliary_shed" class="tag red">辅助负荷已切除</span>
      </div>
      <div v-else class="row">
        <span class="muted small">尚无事件，请由站方值班账号记录告警与支路拓扑。</span>
        <button @click="openIncident">记录告警与支路拓扑</button>
      </div>
      <div v-if="msg" class="msg ok" style="margin-top:10px">{{ msg }}</div>
      <div v-if="error" class="msg err" style="margin-top:10px">{{ error }}</div>
    </div>

    <div class="panel" v-if="detail">
      <h2>站点支路与容量余量</h2>
      <table>
        <thead><tr><th>支路</th><th>类型</th><th>额定功率</th><th>余量</th><th>允许上限</th><th>当前状态</th></tr></thead>
        <tbody>
          <tr v-for="b in detail.branches" :key="b.id">
            <td class="mono">{{ b.code }}</td>
            <td>{{ BRANCH_KIND[b.kind] }}</td>
            <td>{{ b.rated_kw }} kW</td>
            <td>{{ pct(b.headroom_ratio) }}</td>
            <td><b>{{ b.capacity_limit_kw }} kW</b></td>
            <td><span class="tag" :class="b.status === 'connected' || b.status === 'online' ? 'green' : 'gray'">{{ BRANCH_STATUS[b.status] }}</span></td>
          </tr>
        </tbody>
      </table>
      <p class="small muted" style="margin-top:8px">拓扑记录：{{ detail.topology_note }}</p>
    </div>

    <div class="grid cols-2" v-if="detail">
      <div class="panel">
        <h2>两种供电方式容量核算</h2>
        <div class="kv">
          <span class="k">方案A（单支路）</span>
          <span>
            <b>{{ plan.single_branch.served_load_kw }}kW / 上限 {{ plan.single_branch.capacity_limit_kw }}kW</b>；
            关键负荷持续满足
            <span class="tag" :class="plan.single_branch.critical_served ? 'green' : 'red'">{{ plan.single_branch.critical_served ? '是' : '否' }}</span>
            <span v-if="plan.single_branch.margin_kw <= 0" class="tag amber">零余量（{{ plan.single_branch.margin_kw }}kW）</span>
          </span>
          <span class="k">辅助负荷</span><span>{{ plan.single_branch.auxiliary_shed ? '切除，复电并 R1 复投后恢复' : '—' }}</span>
          <span class="k">切换中断</span><span>{{ plan.single_branch.interruption_min }} 分钟（关键回路可承受 {{ site.critical_tolerance_min }} 分钟）</span>
          <span class="k">燃油影响</span><span>{{ plan.single_branch.fuel_impact }}</span>
          <span class="k">方案B（机组）</span>
          <span>
            <b>{{ plan.genset.served_load_kw }}kW / 上限 {{ plan.genset.capacity_limit_kw }}kW</b>；
            关键负荷持续满足
            <span class="tag" :class="plan.genset.critical_served ? 'green' : 'red'">{{ plan.genset.critical_served ? '是' : '否' }}</span>
          </span>
          <span class="k">切换中断</span>
          <span>
            {{ plan.genset.interruption_min }} 分钟
            <span class="tag" :class="plan.genset.interruption_min <= site.critical_tolerance_min ? 'green' : 'red'">
              {{ plan.genset.interruption_min <= site.critical_tolerance_min ? '≤ 可承受中断' : '超过可承受中断' }}
            </span>
          </span>
          <span class="k">燃油影响</span><span>{{ plan.genset.fuel_impact }}</span>
        </div>
        <div class="msg info" style="margin-top:10px">
          反例：R2 额定 {{ plan.naive_rated_check.rated_kw }}kW 看似够带 {{ plan.naive_rated_check.would_serve_kw }}kW，
          但扣除余量后上限仅 {{ plan.single_branch.capacity_limit_kw }}kW → 允许合闸
          <b>{{ plan.naive_rated_check.allowed ? '是' : '否' }}</b>。
        </div>
        <div class="row" style="margin-top:10px">
          <button @click="selectPlan('single_branch')">选定方案A</button>
          <button class="secondary" @click="selectPlan('genset')">选定方案B</button>
        </div>
      </div>

      <div class="panel">
        <h2>实时计量（合闸/切换必须引用已确认读数）</h2>
        <div class="grid cols-3">
          <div>
            <label>阶段</label>
            <select v-model="readingForm.stage">
              <option v-for="(label, key) in READING_STAGE" :key="key" :value="key">{{ label }}</option>
            </select>
          </div>
          <div><label>总负荷 kW</label><input type="number" v-model.number="readingForm.total_load_kw" /></div>
          <div><label>关键负荷 kW</label><input type="number" v-model.number="readingForm.critical_load_kw" /></div>
          <div><label>辅助负荷 kW</label><input type="number" v-model.number="readingForm.auxiliary_load_kw" /></div>
          <div style="display:flex;align-items:flex-end;gap:12px">
            <label class="row" style="margin:0"><input type="checkbox" style="width:auto" v-model="readingForm.confirmed" /> 已确认</label>
            <label class="row" style="margin:0"><input type="checkbox" style="width:auto" v-model="readingForm.auxiliary_shed" /> 辅助已切除</label>
          </div>
          <div class="row" style="align-items:flex-end"><button @click="recordReading">记录计量</button></div>
        </div>
        <table style="margin-top:10px">
          <thead><tr><th>#</th><th>阶段</th><th>总 kW</th><th>关键</th><th>辅助</th><th>确认</th></tr></thead>
          <tbody>
            <tr v-for="r in detail.readings" :key="r.id">
              <td>{{ r.id }}</td>
              <td>{{ READING_STAGE[r.stage] }}</td>
              <td><b>{{ r.total_load_kw }}</b></td>
              <td>{{ r.critical_load_kw }}</td>
              <td>{{ r.auxiliary_load_kw }}</td>
              <td><span class="tag" :class="r.confirmed ? 'green' : 'red'">{{ r.confirmed ? '已确认' : '未确认' }}</span></td>
            </tr>
            <tr v-if="!detail.readings.length"><td colspan="6" class="muted">暂无读数</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="grid cols-2" v-if="detail">
      <div class="panel">
        <h2>操作许可与已发通知</h2>
        <div class="row">
          <select v-model="permitForm.scope" style="width:200px">
            <option value="shed_aux">切除辅助负荷</option>
            <option value="isolate_R1">隔离 R1</option>
            <option value="restore_R1">复投 R1</option>
            <option value="start_genset">启动机组</option>
            <option value="transfer_genset">切至机组</option>
            <option value="restore_aux">恢复辅助负荷</option>
          </select>
          <button @click="issuePermit">签发操作许可</button>
        </div>
        <div class="row" style="margin-top:8px">
          <input v-model="notifyForm.target" placeholder="通知对象（医院通信值班/全院调度）" style="width:240px" />
          <input v-model="notifyForm.message" placeholder="通知内容" style="flex:1" />
          <button class="secondary" @click="notify">记录已发通知</button>
        </div>
        <div class="grid cols-2" style="margin-top:12px">
          <div>
            <h3>许可</h3>
            <table>
              <tbody>
                <tr v-for="p in detail.permits" :key="p.id">
                  <td class="mono small">{{ p.permit_no }}</td>
                  <td class="small">{{ p.scope }}</td>
                  <td><span class="tag" :class="p.status === 'issued' ? 'green' : 'gray'">{{ PERMIT_STATUS[p.status] }}</span></td>
                  <td><button v-if="p.status === 'issued'" class="ghost" @click="revokePermit(p.id)">撤回</button></td>
                </tr>
                <tr v-if="!detail.permits.length"><td class="muted">暂无许可</td></tr>
              </tbody>
            </table>
          </div>
          <div>
            <h3>已发通知</h3>
            <table>
              <tbody>
                <tr v-for="n in detail.notifications" :key="n.id">
                  <td>#{{ n.id }}</td>
                  <td class="small">{{ n.target }}</td>
                  <td class="small muted">{{ n.message }}</td>
                </tr>
                <tr v-if="!detail.notifications.length"><td class="muted">暂无通知</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div class="panel">
        <h2>切换操作（关联许可 / 读数 / 责任人 / 通知）</h2>
        <div class="grid cols-2">
          <div>
            <label>动作</label>
            <select v-model="switchForm.action">
              <option v-for="(label, key) in SWITCH_ACTION" :key="key" :value="key">{{ label }}</option>
            </select>
          </div>
          <div>
            <label>支路（断开/合闸时）</label>
            <select v-model="switchForm.branch_code">
              <option :value="null">（不适用）</option>
              <option v-for="b in detail.branches" :key="b.id" :value="b.code">{{ b.code }}</option>
            </select>
          </div>
          <div>
            <label>关联许可</label>
            <select v-model="switchForm.permit_no">
              <option v-for="p in issuedPermits" :key="p.id" :value="p.permit_no">{{ p.permit_no }}（{{ p.scope }}）</option>
            </select>
          </div>
          <div>
            <label>关联读数阶段</label>
            <select v-model="switchForm.reading_stage">
              <option v-for="(label, key) in READING_STAGE" :key="key" :value="key">{{ label }}</option>
            </select>
          </div>
          <div>
            <label>责任人</label>
            <select v-model="switchForm.responsible">
              <option v-for="u in opsUsers" :key="u.username" :value="u.username">{{ u.display_name }}（{{ u.username }}）</option>
            </select>
          </div>
          <div>
            <label>关联已发通知</label>
            <select v-model="switchForm.notification_id">
              <option v-for="n in detail.notifications" :key="n.id" :value="n.id">#{{ n.id }} {{ n.target }}</option>
            </select>
          </div>
        </div>
        <div class="row end" style="margin-top:10px"><button @click="executeSwitch">执行切换</button></div>
        <table style="margin-top:12px">
          <thead><tr><th>#</th><th>动作</th><th>支路</th><th>许可</th><th>读数</th><th>责任人</th><th>通知</th><th>中断</th></tr></thead>
          <tbody>
            <tr v-for="s in detail.switch_operations" :key="s.id">
              <td>{{ s.id }}</td>
              <td>{{ SWITCH_ACTION[s.action] }}</td>
              <td class="mono">{{ s.branch_code || '—' }}</td>
              <td>{{ s.permit_id ? '#' + s.permit_id : '—' }}</td>
              <td>{{ s.reading_id ? '#' + s.reading_id : '—' }}</td>
              <td>{{ s.responsible_id ? '#' + s.responsible_id : '—' }}</td>
              <td>{{ s.notification_id ? '#' + s.notification_id : '—' }}</td>
              <td>{{ s.interruption_min }} min</td>
            </tr>
            <tr v-if="!detail.switch_operations.length"><td colspan="8" class="muted">暂无切换记录</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="grid cols-2" v-if="detail">
      <div class="panel">
        <h2>厂家复核</h2>
        <p class="small muted">传感器故障 → 撤回召回候选但保留告警；确认模组异常 → 保留召回候选并冻结同批未装件。</p>
        <div class="kv">
          <span class="k">复核结论</span><span><span class="tag" :class="detail.incident.review_result === 'module_anomaly' ? 'red' : detail.incident.review_result === 'sensor_fault' ? 'amber' : 'gray'">{{ REVIEW_RESULT[detail.incident.review_result] }}</span></span>
          <span class="k">召回候选</span><span>{{ RECALL_CANDIDATE[detail.incident.recall_candidate] }}</span>
          <span class="k">告警读数</span><span>{{ detail.incident.alarm_kelvin }} K（{{ detail.incident.alarm_source }}）</span>
        </div>
        <div class="row" style="margin-top:10px">
          <button class="secondary" @click="review('sensor_fault')">判为传感器故障</button>
          <button class="danger" @click="review('module_anomaly')">确认模组异常</button>
        </div>
        <table style="margin-top:12px">
          <thead><tr><th>序列号</th><th>批次</th><th>状态</th><th>槽位</th></tr></thead>
          <tbody>
            <tr v-for="i in detail.inventory" :key="i.id">
              <td class="mono">{{ i.item_serial }}</td>
              <td class="small">{{ i.batch_no }}</td>
              <td><span class="tag" :class="i.status === 'frozen' ? 'red' : i.status === 'removed' ? 'gray' : 'green'">{{ INVENTORY_STATUS[i.status] }}</span></td>
              <td class="mono small">{{ i.slot_code || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="panel">
        <h2>更换、复测与业主确认</h2>
        <div class="row">
          <select v-model="replaceForm.new_serial" style="width:200px">
            <option v-for="i in availableItems" :key="i.id" :value="i.item_serial">{{ i.item_serial }}（{{ i.batch_no }}）</option>
          </select>
          <label class="row" style="margin:0"><input type="checkbox" style="width:auto" v-model="replaceForm.late" /> 替换件迟到</label>
          <button @click="replaceModule">登记更换</button>
        </div>
        <div v-if="detail.temporary_supply.active" class="msg info" style="margin-top:10px">
          临时供电责任：{{ detail.temporary_supply.responsible || '未指派' }}（原因：{{ detail.temporary_supply.reason }}）
        </div>
        <div class="row" style="margin-top:8px">
          <label class="row" style="margin:0"><input type="checkbox" style="width:auto" v-model="retestForm.insulation_pass" /> 绝缘合格</label>
          <label class="row" style="margin:0"><input type="checkbox" style="width:auto" v-model="retestForm.thermal_stable" /> 温升稳定</label>
          <button class="secondary" @click="submitRetest">提交工程复测</button>
        </div>
        <table style="margin-top:10px" v-if="detail.replacements.length">
          <thead><tr><th>拆下件</th><th>槽位</th><th>替换件</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-for="r in detail.replacements" :key="r.id">
              <td class="mono">{{ r.removed_serial }}</td>
              <td class="mono">{{ r.slot_code }}</td>
              <td class="mono">{{ r.new_serial || '—' }}</td>
              <td><span class="tag" :class="r.status === 'installed' ? 'green' : 'amber'">{{ r.status === 'installed' ? '已安装' : '待更换' }}</span></td>
            </tr>
          </tbody>
        </table>
        <div class="row" style="margin-top:12px">
          <input v-model="ownerForm.signer" placeholder="业主签字人" style="width:180px" />
          <select v-model="ownerForm.plan_code" style="width:200px">
            <option v-for="(label, key) in PLAN_CODE" :key="key" :value="key">{{ label }}</option>
          </select>
          <button class="secondary" @click="ownerConfirm">业主确认供电方案</button>
        </div>
        <p v-if="detail.owner_confirmations.length" class="small" style="margin-top:8px">
          已确认：{{ detail.owner_confirmations.map(c => c.signer + ' / ' + PLAN_CODE[c.plan_code]).join('、') }}
        </p>
        <div class="msg info" style="margin-top:10px">业主签字不等于工程复测：复电仍需复测合格记录。</div>
      </div>
    </div>

    <div class="panel" v-if="detail">
      <h2>客户复电</h2>
      <div class="kv">
        <span class="k">复电阻塞项</span>
        <span>
          <span v-if="!detail.restore_blockers.length" class="tag green">无</span>
          <span v-else class="pill-list"><span v-for="(b, i) in detail.restore_blockers" :key="i" class="tag red">{{ b }}</span></span>
        </span>
        <span class="k">复测记录</span>
        <span>
          <span v-if="!detail.retests.length" class="muted">无</span>
          <span v-else class="pill-list">
            <span v-for="r in detail.retests" :key="r.id" class="tag" :class="r.result === 'pass' ? 'green' : 'red'">
              {{ r.module_serial }} {{ r.result === 'pass' ? '合格' : '不合格' }}
            </span>
          </span>
        </span>
      </div>
      <div class="row" style="margin-top:10px">
        <button :disabled="detail.incident.power_restored" @click="restorePower">执行客户复电</button>
      </div>
    </div>

    <div class="panel">
      <h2>审计轨迹（站务相关）</h2>
      <table>
        <thead><tr><th>动作</th><th>对象</th><th>详情</th></tr></thead>
        <tbody>
          <tr v-for="log in stationLogs" :key="log.id">
            <td class="mono small">{{ log.action }}</td>
            <td class="small">{{ log.entity }} #{{ log.entity_id }}</td>
            <td class="small muted">{{ JSON.stringify(log.detail) }}</td>
          </tr>
          <tr v-if="!stationLogs.length"><td colspan="3" class="muted">暂无</td></tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { api } from '../api'
import {
  BRANCH_KIND, BRANCH_STATUS, INCIDENT_STATUS, INVENTORY_STATUS, PERMIT_STATUS,
  PLAN_CODE, READING_STAGE, RECALL_CANDIDATE, REVIEW_RESULT, SWITCH_ACTION, tagClass,
} from '../statusLabels'

const incidents = ref([])
const selectedId = ref(null)
const detail = ref(null)
const overview = ref({ sites: [], incidents: [] })
const users = ref([])
const logs = ref([])
const msg = ref('')
const error = ref('')

const site = computed(() => overview.value.sites[0] || {
  critical_load_kw: 40, auxiliary_load_kw: 6, total_load_kw: 46,
  headroom_ratio: 0.2, critical_tolerance_min: 15,
})
const plan = computed(() => detail.value?.plans_evaluation.plans || {
  single_branch: {}, genset: {}, naive_rated_check: {},
})
const issuedPermits = computed(() => (detail.value?.permits || []).filter(p => p.status === 'issued'))
const availableItems = computed(() => (detail.value?.inventory || [])
  .filter(i => i.status === 'available'))
const opsUsers = computed(() => users.value.filter(u => ['station_ops', 'installer', 'admin'].includes(u.role)))
const stationLogs = computed(() => logs.value.filter(l => l.entity === 'station_incident' || l.entity === 'station_permit'))

const readingForm = reactive({
  stage: 'initial', total_load_kw: 46, critical_load_kw: 40, auxiliary_load_kw: 6,
  confirmed: true, auxiliary_shed: false,
})
const permitForm = reactive({ scope: 'shed_aux' })
const notifyForm = reactive({ target: '医院通信值班', message: '' })
const switchForm = reactive({
  action: 'shed_auxiliary', branch_code: null, permit_no: '',
  reading_stage: 'initial', responsible: '', notification_id: null,
})
const replaceForm = reactive({ new_serial: '', late: false })
const retestForm = reactive({ insulation_pass: true, thermal_stable: true })
const ownerForm = reactive({ signer: '冯业主', plan_code: 'single_branch' })

const pct = (v) => `${Math.round((v || 0) * 100)}%`
const statusTag = (s) => ({
  alarming: 'red', reviewing: 'amber', isolating: 'amber', replacing: 'amber',
  retesting: 'amber', awaiting_owner: 'amber', restored: 'green', closed: 'gray',
}[s] || 'gray')

function flash(text) { msg.value = text; error.value = '' }
function fail(e) { error.value = e.message; msg.value = '' }

async function loadOverview() {
  overview.value = await api.get('/api/station/overview')
  incidents.value = overview.value.incidents
  if (!selectedId.value && incidents.value.length) selectedId.value = incidents.value[0].id
  if (selectedId.value) await loadDetail()
}
async function loadDetail() {
  if (!selectedId.value) return
  detail.value = await api.get(`/api/station/incidents/${selectedId.value}`)
  const firstIssued = issuedPermits.value[0]
  if (firstIssued) switchForm.permit_no = firstIssued.permit_no
  const firstNote = detail.value.notifications[0]
  if (firstNote) switchForm.notification_id = firstNote.id
  if (opsUsers.value.length && !switchForm.responsible) switchForm.responsible = opsUsers.value[0].username
}
async function refresh(text) { await loadOverview(); logs.value = await api.get('/api/audit/logs'); flash(text) }

async function openIncident() {
  try {
    const r = await api.post('/api/station/incidents', {})
    selectedId.value = r.incident.id
    await refresh('已记录告警与支路拓扑')
  } catch (e) { fail(e) }
}
async function selectPlan(code) {
  try {
    await api.post('/api/station/plans/select', {
      incident_id: selectedId.value, plan_code: code,
    })
    await refresh(`已选定 ${PLAN_CODE[code]}`)
  } catch (e) { fail(e) }
}
async function recordReading() {
  try {
    await api.post('/api/station/readings', { incident_id: selectedId.value, ...readingForm })
    await refresh('计量已记录')
  } catch (e) { fail(e) }
}
async function issuePermit() {
  try {
    await api.post('/api/station/permits', { incident_id: selectedId.value, scope: permitForm.scope })
    await refresh('操作许可已签发')
  } catch (e) { fail(e) }
}
async function revokePermit(id) {
  try {
    await api.post('/api/station/permits/revoke', { permit_id: id, reason: '站方撤回' })
    await refresh('许可已撤回')
  } catch (e) { fail(e) }
}
async function notify() {
  try {
    if (!notifyForm.message) notifyForm.message = `R1 温升告警处置：拟${switchForm.action === 'shed_auxiliary' ? '切除辅助负荷' : '调整供电方式'}`
    await api.post('/api/station/notifications', { incident_id: selectedId.value, ...notifyForm })
    notifyForm.message = ''
    await refresh('已发通知已记录')
  } catch (e) { fail(e) }
}
async function executeSwitch() {
  try {
    await api.post('/api/station/switches', { incident_id: selectedId.value, ...switchForm })
    await refresh('切换操作已执行')
  } catch (e) { fail(e) }
}
async function review(result) {
  try {
    await api.post('/api/station/reviews', { incident_id: selectedId.value, result })
    await refresh(result === 'sensor_fault' ? '判为传感器故障：召回候选已撤回，告警保留' : '确认模组异常：同批未装件已冻结')
  } catch (e) { fail(e) }
}
async function replaceModule() {
  try {
    await api.post('/api/station/replacements', {
      incident_id: selectedId.value, new_serial: replaceForm.new_serial || null,
      late: replaceForm.late, temporary_supply_reason: 'replacement_late',
      temporary_supply_responsible: switchForm.responsible || null,
    })
    await refresh(replaceForm.late ? '替换件迟到：已显示临时供电责任' : '更换已登记')
  } catch (e) { fail(e) }
}
async function submitRetest() {
  try {
    await api.post('/api/station/retests', { incident_id: selectedId.value, ...retestForm })
    await refresh('工程复测已提交')
  } catch (e) { fail(e) }
}
async function ownerConfirm() {
  try {
    await api.post('/api/station/owner-confirmations', {
      incident_id: selectedId.value, ...ownerForm,
    })
    await refresh('业主已确认供电方案（注意：不能替代工程复测）')
  } catch (e) { fail(e) }
}
async function restorePower() {
  try {
    await api.post('/api/station/restore', {
      incident_id: selectedId.value, responsible: switchForm.responsible,
    })
    await refresh('客户复电完成')
  } catch (e) { fail(e) }
}

onMounted(async () => {
  users.value = await api.get('/api/auth/users')
  logs.value = await api.get('/api/audit/logs')
  await loadOverview()
})
</script>
