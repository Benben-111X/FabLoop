// 探针 R3：DRC 与器件。
//
// 背景：官方 DFM 在标准构建上不可用（reason=NOT_PRIVATE，已实测），所以此前
// 「二次复核」只能是我自己写的预检。但 `doc api` 列出了 `PCB_Drc` 类，
// 带 `check` / `checkDetailed` / `getDrcResult` 与整套设计规则配置接口 ——
// 这说明 **DRC 引擎是有的**，只是之前没找到入口。
//
// 本轮要钉死四件事：
//   1. `checkDetailed()` 在已知缺陷板上到底抓到什么（我们自建预检报了 2 条：
//      N12 走线 0.080 < 0.100、N12 孔环 0.127 < 0.130）；
//   2. 它的 state 有 notChecked/checking/passed/failed/incomplete 五态，
//      **incomplete 不能当通过** —— 文档明说检查规则失败时抛 INCOMPLETE_RESULT；
//   3. 器件的位号/坐标/旋转/层/料号能不能一次拿全（贴装表与 BOM 的基础）；
//   4. 焊盘的助焊（钢网）扩展字段实际长什么样（钢网开口面积的来源）。
//
// 只读：不 create/modify/delete，不 save。
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const err = (e) => {
  const s = String((e && (e.message || e.stack)) || e);
  return s.length > 600 ? s.slice(0, 600) : s;
};
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const MM = 1 / 0.0254;
const toMm = (v) => +(v * 0.0254).toFixed(6);

// ---- 0. 打开工程里的 PCB（DRC 只对板生效）----
try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程，先 open --path <工程>');
  out.project = { name: proj.friendlyName, uuid: proj.uuid };
  // 注意：刚 `open --path` 之后 `getAllPcbsInfo()` 会连续返回空数组（NOTES 第 13 条），
  // 从 proj.data 里走文档树才稳（extract.js 同款做法）。
  const found = [];
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (it.pcb && it.pcb.uuid) found.push({ boardName: it.name, uuid: it.pcb.uuid, name: it.pcb.name });
      if (it.itemType === 'PCB' && it.uuid) found.push({ boardName: null, uuid: it.uuid, name: it.name });
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj.data);
  if (!found.length) throw new Error('工程里没有 PCB');
  const tabId = await eda.dmt_EditorControl.openDocument(found[0].uuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  out.doc = { pcb: found[0].name, uuid: found[0].uuid, tabId, found: found.length };
} catch (e) { out.doc = { error: err(e) }; }

// ---- 1. 设计规则配置（决定 DRC 到底按什么判）----
try {
  out.ruleConfigName = await eda.pcb_Drc.getCurrentRuleConfigurationName();
  note('getCurrentRuleConfigurationName', 'ok');
} catch (e) { out.ruleConfigName_error = err(e); }

try {
  const cfg = await eda.pcb_Drc.getCurrentRuleConfiguration();
  out.ruleConfigType = Array.isArray(cfg) ? 'array' : typeof cfg;
  // 配置可能是巨大对象：只留键名与一层结构，避免载荷过大
  if (cfg && typeof cfg === 'object') {
    out.ruleConfigKeys = Array.isArray(cfg) ? cfg.length + ' items' : Object.keys(cfg);
    const s = JSON.stringify(cfg);
    out.ruleConfigSize = s.length;
    out.ruleConfigSample = s.slice(0, 1500);
  }
} catch (e) { out.ruleConfig_error = err(e); }

// ---- 2. 最近一次 DRC 结果（多半是 notChecked）----
try {
  const r = await eda.pcb_Drc.getDrcResult();
  out.drcResult = r && typeof r === 'object'
    ? { state: r.state, totalCount: r.totalCount, failedItems: r.failedItems,
        checkedAt: r.checkedAt, violations: list(r.violations).length }
    : { raw: String(r) };
} catch (e) { out.drcResult_error = err(e); }

// ---- 3. 真跑一次 checkDetailed ----
// 文档：检查失败的规则会让它抛 INCOMPLETE_RESULT —— 这个分支必须原样记下来，
// 因为它意味着「没查全」，而不是「没问题」。
try {
  const t0 = Date.now();
  const det = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
  out.drcDetailedMs = Date.now() - t0;
  out.drcDetailed = {
    state: det && det.state,
    totalCount: det && det.totalCount,
    failedItems: det && det.failedItems,
    checkedAt: det && det.checkedAt,
    groups: det && det.groups,
    violationCount: list(det && det.violations).length,
    first5: list(det && det.violations).slice(0, 5).map((v) => ({
      ruleName: v.ruleName, errorType: v.errorType, net: v.net,
      position: v.position, obj1: v.obj1, obj1Type: v.obj1Type,
      obj2: v.obj2, obj2Type: v.obj2Type,
      minDistance: v.minDistance, clearance: v.clearance,
      explanation: (v.explanation || '').slice(0, 120),
    })),
    // 规则名去重：用来确认「我们截的缺陷，官方是按哪条规则报的」
    ruleNames: [...new Set(list(det && det.violations).map((v) => v.ruleName))],
  };
} catch (e) {
  out.drcDetailed_error = err(e);
  out.drcDetailed_errorName = (e && (e.name || e.code)) || null;
}

// ---- 4. 布尔门禁（CI 用）----
try {
  out.drcBoolean = await eda.pcb_Drc.check(true, false, false);
} catch (e) { out.drcBoolean_error = err(e); }

// ---- 5. 器件：贴装表 / BOM 的数据源 ----
let comps = [];
try {
  comps = list(await eda.pcb_PrimitiveComponent.getAll());
  out.componentCount = comps.length;
  out.componentSample = comps.slice(0, 3).map((c) => {
    const rec = {};
    const g = (m) => { try { return typeof c[m] === 'function' ? c[m]() : undefined; } catch (e) { return '<err>'; } };
    rec.designator = g('getState_Designator');
    rec.name = g('getState_Name');
    rec.layer = g('getState_Layer');
    rec.x_mil = g('getState_X');
    rec.y_mil = g('getState_Y');
    rec.rotation = g('getState_Rotation');
    rec.addIntoBom = g('getState_AddIntoBom');
    rec.manufacturer = g('getState_Manufacturer');
    rec.manufacturerId = g('getState_ManufacturerId');
    rec.supplier = g('getState_Supplier');
    rec.supplierId = g('getState_SupplierId');
    rec.footprint = g('getState_Footprint');
    return rec;
  });
} catch (e) { out.component_error = err(e); }

try {
  out.componentPropertyNames = await eda.pcb_PrimitiveComponent.getAllPropertyNames();
} catch (e) { out.componentPropertyNames_error = err(e); }

// ---- 6. 一个器件的焊盘 + 助焊扩展 ----
try {
  if (comps.length) {
    const c0 = comps[0];
    const pid = c0.getState_PrimitiveId();
    const pins = list(await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(pid));
    out.pinCount0 = pins.length;
    out.pins0 = pins.slice(0, 4).map((p) => {
      const rec = { id: p.getState_PrimitiveId ? p.getState_PrimitiveId() : (p.primitiveId || '?') };
      try {
        rec.padNumber = p.getState_PadNumber();
        rec.layer = p.getState_Layer();
        rec.x_mm = toMm(p.getState_X());
        rec.y_mm = toMm(p.getState_Y());
        const pad = p.getState_Pad();
        rec.pad = pad ? { shape: pad[0], w_mm: toMm(pad[1]), h_mm: toMm(pad[2]) } : null;
        const m = p.getState_SolderMaskAndPasteMaskExpansion();
        rec.mask = m;   // {topSolderMask, bottomSolderMask, topPasteMask, bottomPasteMask}
      } catch (e) { rec.error = err(e); }
      return rec;
    });
    // 器件自身焊盘对象（IPCB_PrimitiveComponentPad）与 getAllPins 的差别也记一笔
    try {
      const all = list(await c0.getAllPins());
      out.getAllPins0 = { count: all.length, first: Object.keys(all[0] || {}).slice(0, 12) };
    } catch (e) { out.getAllPins0_error = err(e); }
  }
} catch (e) { out.pins_error = err(e); }

// ---- 7. 焊盘总数（钢网表要遍历全部焊盘）----
try {
  const padIds = list(await eda.pcb_PrimitivePad.getAllPrimitiveId());
  out.padTotal = padIds.length;
} catch (e) { out.padTotal_error = err(e); }

out.ok = true;
return out;
