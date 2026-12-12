// 探针 R4b：器件的 otherProperty 实值与助焊扩展单位。
//
// 上一轮拿到 11 个器件，但发现两处必须先钉死再写代码：
//   1. `getState_Name()` 返回的是 `={Value}` —— 这是**表达式占位符**，不是值。
//      直接拿它当 BOM 的 Comment 列，整张 BOM 会写满 "={Value}"，而没人看得出错。
//   2. `getState_SolderMaskAndPasteMaskExpansion()` 全板 topPasteMask 都是 0，
//      阻焊是 2。2 若按 mil 读是 0.0508 mm（合理），按 mm 读是 2 mm（荒谬）。
//      钢网开口要拿这个值，单位错一步就是钢网开大一倍。
// 只读。
const out = { comps: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const toMm = (v) => (typeof v === 'number' ? +(v * 0.0254).toFixed(6) : v);

try {
  const comps = list(await eda.pcb_PrimitiveComponent.getAll());
  out.count = comps.length;
  for (const c of comps) {
    const rec = { designator: c.getState_Designator(), layer: c.getState_Layer() };
    try { rec.name_raw = c.getState_Name(); } catch (e) { rec.name_raw = '<err>'; }
    try {
      const op = c.getState_OtherProperty() || {};
      rec.value = op['Value'] ?? null;
      rec.lcsc_name = op['LCSC Part Name'] ?? null;
      rec.supplier_footprint = op['Supplier Footprint'] ?? null;
      rec.part_class = op['JLCPCB Part Class'] ?? null;
      rec.footprint_prop = op['Footprint'] ?? null;
      rec.datasheet_has = !!op['Datasheet'];
    } catch (e) { rec.op_error = String(e && e.message || e).slice(0, 120); }
    try {
      const fp = c.getState_Footprint();
      rec.fp_name = fp && fp.name;
    } catch (e) { /* 忽略 */ }
    try {
      rec.addIntoBom = c.getState_AddIntoBom();
      rec.rotation_raw = c.getState_Rotation();
    } catch (e) { /* 忽略 */ }
    out.comps.push(rec);
  }
} catch (e) { out.error = String((e && e.stack) || e).slice(0, 400); }

// 全板焊盘的助焊扩展分布（找非 0 的样本来定单位）
try {
  const pads = list(await eda.pcb_PrimitivePad.getAll());
  const hist = {};
  const nonZero = [];
  for (const p of pads) {
    let m, layer, pad;
    try { m = p.getState_SolderMaskAndPasteMaskExpansion(); layer = p.getState_Layer(); pad = p.getState_Pad(); }
    catch (e) { continue; }
    if (!m) continue;
    const key = [m.topSolderMask, m.bottomSolderMask, m.topPasteMask, m.bottomPasteMask].join('/');
    hist[key] = (hist[key] || 0) + 1;
    if (nonZero.length < 5 && (m.topPasteMask || m.bottomPasteMask)) {
      nonZero.push({ layer, mask: m, pad });
    }
  }
  out.maskHist = hist;
  out.maskNonZeroSamples = nonZero;
} catch (e) { out.mask_error = String(e && e.message || e).slice(0, 200); }

// 器件焊盘批量：按 pad 尺寸分组，供钢网面积比用（顺带确认 pad 形状枚举值）
try {
  const ids = list(await eda.pcb_PrimitivePad.getAllPrimitiveId());
  out.padIds = ids.length;
} catch (e) { out.padIds_error = 1; }

out.ok = true;
return out;
