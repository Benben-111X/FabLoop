// 探针第二轮：真去改一次，再回读，验证 toAsync → setState_* → done 这条路走不走得通。
// 第一轮的结论（记进 NOTES_platform）：
//   1. host 对象是 Proxy，`Object.getOwnPropertyNames` 返回空 —— 反射拿不到方法名，
//      只能查 `doc api --class-name IPCB_*` 或硬试 `typeof obj[name] === 'function'`
//   2. `eda.pcb_PrimitivePad.create()` 的返回值上**没有** getState_PadWidth；
//      盘径在 `getState_Pad()` 里，形如 `['ELLIPSE', w, h]`
//   3. 改法不是 `modify()`，而是：`toAsync()` → `setState_*()` → `done()`
//
// 本探针逐条验：
//   A. 焊盘改盘径（原地修复孔环 = 改这个）
//   B. 焊盘改孔径
//   C. 折线改线宽（原地修复线宽 = 改这个）
//   D. 直线改线宽
//   E. 改完 save，再重新 getAll 回读，确认落到盘上
const out = { steps: [], cases: [] };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(4);
const toMm = (mil) => +(mil * 0.0254).toFixed(4);
const has = (o, n) => { try { return typeof o[n] === 'function'; } catch (e) { return false; } };

function shapeOf(v) {
  try { return Array.isArray(v) ? v.map((x) => (typeof x === 'number' ? toMm(x) : x)) : v; }
  catch (e) { return String(v); }
}

try {
  const name = 'FLR_MOD2_' + Date.now();
  const uuid = await eda.dmt_Project.createProject(
    name, name, undefined, undefined, '原地修复 API 探针（改）');
  if (!uuid) throw new Error('createProject 返回 undefined');
  out.name = name;
  out.uuid = uuid;
  await new Promise((r) => setTimeout(r, 2500));

  let pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  if (!pcbs.length) {
    await eda.dmt_Pcb.createPcb();
    await new Promise((r) => setTimeout(r, 2500));
    pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  }
  if (!pcbs.length) throw new Error('建不出 PCB');
  const pcbUuid = pcbs[0].uuid;
  const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  note('opened', tabId);

  // ---------- A. 焊盘改盘径 ----------
  const X = 2000, Y = 2000;
  const pad = await eda.pcb_PrimitivePad.create(
    1, '1', X, Y, 0, ['ELLIPSE', mm(0.5588), mm(0.5588)], 'N12',
    ['ROUND', mm(0.254)], 0, 0, 0, false, 0);
  const padId = pad.getState_PrimitiveId();
  const padBefore = pad.getState_Pad();
  const holeBefore = pad.getState_Hole();
  // 目标：盘径 0.5588 → 0.60，孔不动
  const a = pad.toAsync();
  a.setState_Pad(['ELLIPSE', mm(0.60), mm(0.60)]);
  await a.done();
  let ref = await eda.pcb_PrimitivePad.get(padId);
  out.cases.push({
    case: 'A 焊盘改盘径',
    before_mm: shapeOf(padBefore),
    after_mm: shapeOf(ref.getState_Pad()),
    hole_before_mm: shapeOf(holeBefore),
    hole_after_mm: shapeOf(ref.getState_Hole()),
    expect_mm: 0.60,
  });

  // ---------- B. 焊盘改孔径 ----------
  const b = ref.toAsync();
  b.setState_Hole(['ROUND', mm(0.30)]);
  await b.done();
  ref = await eda.pcb_PrimitivePad.get(padId);
  out.cases.push({
    case: 'B 焊盘改孔径',
    before_mm: shapeOf(ref.getState_Hole()),
    expect_mm: 0.30,
  });

  // ---------- C. 折线改线宽 ----------
  // 上一轮失败原因：多边形源缺 'L' 指令；第二参是**层 id**（11=板框，1=顶层铜）
  const src = [X, -Y, 'L', X + 200, -Y];
  const poly = await eda.pcb_PrimitivePolyline.create(
    'N12', 1, eda.pcb_MathPolygon.createPolygon(src), mm(0.4), false);
  if (!poly) throw new Error('折线创建失败（返回 undefined）');
  const polyId = poly.getState_PrimitiveId();
  const polyBefore = poly.getState_LineWidth();
  const c = poly.toAsync();
  c.setState_LineWidth(mm(0.5));
  await c.done();
  const polyRef = await eda.pcb_PrimitivePolyline.get(polyId);
  out.cases.push({
    case: 'C 折线改线宽',
    before_mm: toMm(polyBefore),
    after_mm: toMm(polyRef.getState_LineWidth()),
    expect_mm: 0.50,
  });

  // ---------- D. 直线改线宽 ----------
  let lineCase = { case: 'D 直线改线宽', skipped: true };
  try {
    const ln = await eda.pcb_PrimitiveLine.create(
      1, 'N12', X, Y + 300, X + 200, Y + 300, mm(0.3), false);
    if (ln) {
      const lnId = ln.getState_PrimitiveId();
      const before = ln.getState_LineWidth();
      const d = ln.toAsync();
      d.setState_LineWidth(mm(0.35));
      await d.done();
      const lnRef = await eda.pcb_PrimitiveLine.get(lnId);
      lineCase = { case: 'D 直线改线宽', before_mm: toMm(before),
                   after_mm: toMm(lnRef.getState_LineWidth()), expect_mm: 0.35 };
    } else {
      lineCase.err = 'create 返回 undefined';
    }
  } catch (e) {
    lineCase.err = String((e && e.message) || e).slice(0, 160);
  }
  out.cases.push(lineCase);

  // ---------- E. 保存 + 重新读盘 ----------
  out.saved = await eda.pcb_Document.save();
  const padsNow = list(await eda.pcb_PrimitivePad.getAll())
    .filter((p) => p.getState_PrimitiveId() === padId);
  out.after_save = {
    pad_found: padsNow.length,
    pad_mm: padsNow.length ? shapeOf(padsNow[0].getState_Pad()) : null,
    hole_mm: padsNow.length ? shapeOf(padsNow[0].getState_Hole()) : null,
  };

  // 探针自己造的对象要删掉，别留脏东西
  await eda.pcb_PrimitivePad.delete(padId);
  await eda.pcb_PrimitivePolyline.delete(polyId);
  out.cleaned = true;
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
