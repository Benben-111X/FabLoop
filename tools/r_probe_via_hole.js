// 探针 R7：过孔孔径能不能改（这是「原地修复」最后一环）。
//
// 已知（docs/NOTES_platform.md 第 24~25 条）：
//   焊盘的 `setState_Hole(['ROUND', v])` 四种写法全部无效，孔会被写成跟盘径一样大。
//   所以修复一直只敢加外径、不敢碰孔径。
// 但板厂规则集里 `viaInnerdiameterMin = 0.300` —— 缺陷板的过孔是 0.254，
// **低于最小机械钻孔**。这种孔板厂根本钻不出来，加多大的外径都没用。
//
// 而 Via 这个类有两个 Pad 上没有的专用 setter：
//   setState_HoleDiameter / setState_Diameter
// 所以「焊盘孔改不动」不等于「过孔孔改不动」。这里实测。
//
// 单位：`setState_Diameter` 实测吃 mil（NOTES 第 25 条）。HoleDiameter 一并按 mil 试，
// 失败再试 mm —— 两种都记下来，不猜。
const out = { steps: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(6);          // mm -> mil
const toMm = (v) => +(v * 0.0254).toFixed(6);    // mil -> mm
const err = (e) => String((e && (e.message || e.stack)) || e).slice(0, 300);

const snap = (v) => ({
  id: v.getState_PrimitiveId(),
  net: v.getState_Net(),
  hole_mm: toMm(v.getState_HoleDiameter()),
  dia_mm: toMm(v.getState_Diameter()),
  hole_raw: v.getState_HoleDiameter(),
  dia_raw: v.getState_Diameter(),
  x: v.getState_X(), y: v.getState_Y(),
});

try {
  const vias = list(await eda.pcb_PrimitiveVia.getAll());
  out.viaCount = vias.length;
  out.vias = vias.map(snap);
} catch (e) { out.viaError = err(e); }

// ---- 1. 用 mil 值改：孔 0.3 mm、外径 0.6 mm ----
try {
  const vias = list(await eda.pcb_PrimitiveVia.getAll());
  if (!vias.length) throw new Error('板上没有过孔');
  const v = vias[0];
  const id = v.getState_PrimitiveId();
  out.before = snap(v);

  const a = v.toAsync();
  a.setState_HoleDiameter(mm(0.30));
  a.setState_Diameter(mm(0.60));
  await a.done();

  const ref = await eda.pcb_PrimitiveVia.get(id);
  out.afterMil = ref ? snap(ref) : null;
  out.afterMil.hole_ok = out.afterMil.hole_mm >= 0.29;
  out.afterMil.hole_delta_mm = +(out.afterMil.hole_mm - 0.30).toFixed(6);
} catch (e) { out.milError = err(e); }

// ---- 2. 若 mil 没生效，再试 mm 原值（孔不动才算失败，动了就记下哪种生效）----
try {
  const vias = list(await eda.pcb_PrimitiveVia.getAll());
  const v = vias[0];
  const cur = v.getState_HoleDiameter();
  if (Math.abs(toMm(cur) - 0.30) > 0.002) {
    const id = v.getState_PrimitiveId();
    const a = v.toAsync();
    a.setState_HoleDiameter(0.30);       // 当作 mm
    a.setState_Diameter(0.60);
    await a.done();
    const ref = await eda.pcb_PrimitiveVia.get(id);
    out.afterMm = snap(ref);
    out.mmTried = true;
  } else {
    out.mmTried = false;
    out.mmNote = 'mil 那次已经生效，不再试 mm 口径';
  }
} catch (e) { out.mmError = err(e); }

// ---- 3. 只改孔不改外径，看是否被「孔>盘」钳制（诊断用）----
try {
  const vias = list(await eda.pcb_PrimitiveVia.getAll());
  const v = vias[0];
  const id = v.getState_PrimitiveId();
  const a = v.toAsync();
  a.setState_HoleDiameter(mm(0.45));   // 只把孔推到接近盘径
  await a.done();
  const ref = await eda.pcb_PrimitiveVia.get(id);
  out.clampTest = { requested_hole_mm: 0.45, got: snap(ref) };
  // 改回目标值
  const a2 = (await eda.pcb_PrimitiveVia.get(id)).toAsync();
  a2.setState_HoleDiameter(mm(0.30));
  a2.setState_Diameter(mm(0.60));
  await a2.done();
  out.clampTestRestored = snap(await eda.pcb_PrimitiveVia.get(id));
} catch (e) { out.clampError = err(e); }

// ---- 4. 落盘 ----
try {
  out.saved = await eda.pcb_Document.save();
} catch (e) { out.saveError = err(e); }

out.ok = true;
return out;
