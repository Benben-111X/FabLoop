// 探针 R4：器件 / 焊盘 / 助焊扩展（钢网的数据源）。
//
// 为什么要探：extract.json 的 `_missing` 里明写着
//   `components` — 「探针未返回器件（E3 之前抽取的载荷不含该段）」
// 这是整份报告里唯一一个「本该有、但一直空着」的段落。而 BOM / 贴装坐标 /
// 钢网开口全都建立在它上面 —— 没有器件，就只能做「板子几何」的检查，
// 做不了「能不能贴、钢网开得对不对」。
//
// 只读：不 create / modify / delete，不 save。
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const err = (e) => {
  const s = String((e && (e.message || e.stack)) || e);
  return s.length > 600 ? s.slice(0, 600) : s;
};
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const toMm = (v) => (typeof v === 'number' ? +(v * 0.0254).toFixed(6) : v);

try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程');
  out.project = { name: proj.friendlyName };
  const found = [];
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (it.pcb && it.pcb.uuid) found.push({ uuid: it.pcb.uuid, name: it.pcb.name, board: it.name });
      if (it.itemType === 'PCB' && it.uuid) found.push({ uuid: it.uuid, name: it.name, board: null });
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj.data);
  if (!found.length) throw new Error('工程里没有 PCB');
  const tabId = await eda.dmt_EditorControl.openDocument(found[0].uuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  out.doc = { pcb: found[0].name, tabId };
} catch (e) { out.doc = { error: err(e) }; }

// ---- 1. 器件清单 ----
let comps = [];
try {
  comps = list(await eda.pcb_PrimitiveComponent.getAll());
  out.componentCount = comps.length;
  const g = (c, m) => { try { return typeof c[m] === 'function' ? c[m]() : null; } catch (e) { return '<err>'; } };

  // 全量导出（贴装表 / BOM 要的就是这个），先只留关键字段
  out.components = comps.map((c) => {
    const fp = g(c, 'getState_Footprint');
    return {
      id: g(c, 'getState_PrimitiveId'),
      designator: g(c, 'getState_Designator'),
      name: g(c, 'getState_Name'),
      layer: g(c, 'getState_Layer'),
      x_mil: g(c, 'getState_X'),
      y_mil: g(c, 'getState_Y'),
      rotation: g(c, 'getState_Rotation'),
      addIntoBom: g(c, 'getState_AddIntoBom'),
      manufacturer: g(c, 'getState_Manufacturer'),
      manufacturerId: g(c, 'getState_ManufacturerId'),
      supplier: g(c, 'getState_Supplier'),
      supplierId: g(c, 'getState_SupplierId'),
      footprint: fp && typeof fp === 'object' ? { uuid: fp.uuid, name: fp.name, title: fp.title } : fp,
      uniqueId: g(c, 'getState_UniqueId'),
    };
  });
  out.componentKeys = comps.length ? Object.keys(comps[0].getState_OtherProperty
    ? (comps[0].getState_OtherProperty() || {}) : {}) : [];
} catch (e) { out.component_error = err(e); }

try {
  const names = await eda.pcb_PrimitiveComponent.getAllPropertyNames();
  out.propertyNames = list(names).slice(0, 60);
} catch (e) { out.propertyNames_error = err(e); }

// ---- 2. 单个器件的焊盘（含助焊扩展 = 钢网开口的原始输入）----
try {
  if (comps.length) {
    const c0 = comps[0];
    const pid = c0.getState_PrimitiveId();
    out.pinProbeOf = c0.getState_Designator ? c0.getState_Designator() : pid;
    const pins = list(await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(pid));
    out.pinCount = pins.length;
    out.pins = pins.slice(0, 6).map((p) => {
      const rec = {};
      try {
        rec.id = p.getState_PrimitiveId();
        rec.padNumber = p.getState_PadNumber();
        rec.layer = p.getState_Layer();
        rec.x_mm = toMm(p.getState_X());
        rec.y_mm = toMm(p.getState_Y());
        rec.rotation = p.getState_Rotation();
        rec.net = p.getState_Net ? p.getState_Net() : null;
        const pad = p.getState_Pad();
        rec.pad_raw = pad;
        rec.pad_mm = pad ? [pad[0], toMm(pad[1]), toMm(pad[2])] : null;
        rec.mask = p.getState_SolderMaskAndPasteMaskExpansion();
        rec.metallization = p.getState_Metallization ? p.getState_Metallization() : null;
      } catch (e) { rec.error = err(e); }
      return rec;
    });
  }
} catch (e) { out.pins_error = err(e); }

// ---- 3. 全板焊盘数（钢网表必须遍历全部，不能只看器件下的）----
try {
  out.padTotal = list(await eda.pcb_PrimitivePad.getAllPrimitiveId()).length;
  const pads = list(await eda.pcb_PrimitivePad.getAll());
  out.padLayers = {};
  let maskSamples = 0;
  for (const p of pads) {
    try {
      const l = p.getState_Layer();
      out.padLayers[l] = (out.padLayers[l] || 0) + 1;
      if (maskSamples < 3) {
        const m = p.getState_SolderMaskAndPasteMaskExpansion();
        if (m && (m.topPasteMask !== undefined)) {
          (out.pasteMaskSamples = out.pasteMaskSamples || []).push({
            layer: l, mask: m, pad: p.getState_Pad(),
          });
          maskSamples++;
        }
      }
    } catch (e) { /* 单个焊盘读失败不该拖垮全表 */ }
  }
} catch (e) { out.pad_error = err(e); }

// ---- 4. DRC 在真实板上跑一次（顺带确认 getDrcResult 会随 check 更新）----
try {
  const t0 = Date.now();
  const det = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
  out.drcMs = Date.now() - t0;
  out.drc = {
    state: det && det.state,
    totalCount: det && det.totalCount,
    failedItems: det && det.failedItems,
    violationCount: list(det && det.violations).length,
    ruleNames: [...new Set(list(det && det.violations).map((v) => v.ruleName))].slice(0, 20),
    errorTypes: [...new Set(list(det && det.violations).map((v) => v.errorType))].slice(0, 20),
  };
  const after = await eda.pcb_Drc.getDrcResult();
  out.drcAfter = { state: after && after.state, totalCount: after && after.totalCount,
                   failedItems: after && after.failedItems };
} catch (e) { out.drc_error = err(e); out.drc_errorName = (e && (e.name || e.code)) || null; }

out.ok = true;
return out;
