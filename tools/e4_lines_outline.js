// 场景 C：板框不是一条折线，而是 4 条独立直线（真实工程里非常常见）。
// 顺便验证：折线用 SVG 坐标、直线用笛卡尔坐标，两种画法落在同一片物理位置时，
// 抽取出来的尺寸必须一致 —— 否则坐标系那一层就错了。
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const st = (o, m) => { try { const f = o && o[m]; return typeof f === 'function' ? f.call(o) : null; } catch (e) { return null; } };
const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(4);

const X0 = 2000, Y0 = 2000, W = mm(60), H = mm(40);

try {
  const info = await eda.dmt_Board.getBoardInfo('Board1');
  await eda.dmt_EditorControl.openDocument(info.pcb.uuid);
  for (let i = 0; i < 40; i++) {
    const s = await eda.dmt_EditorControl.getDocumentReadyState();
    if (s === true || s === 'ready' || s === 1) break;
    await new Promise((r) => setTimeout(r, 250));
  }

  const polys = list(await eda.pcb_PrimitivePolyline.getAll())
    .filter((p) => st(p, 'getState_Layer') === 11);
  if (polys.length) {
    await eda.pcb_PrimitivePolyline.delete(polys.map((p) => p.getState_PrimitiveId()));
    note('deletedPolylines', polys.length);
  }

  const EDGES = [
    [X0, Y0, X0 + W, Y0],
    [X0 + W, Y0, X0 + W, Y0 + H],
    [X0 + W, Y0 + H, X0, Y0 + H],
    [X0, Y0 + H, X0, Y0],
  ];
  for (const [x1, y1, x2, y2] of EDGES) {
    const ln = await eda.pcb_PrimitiveLine.create('', 11, x1, y1, x2, y2, mm(0.2), false);
    note('line', ln && ln.getState_PrimitiveId());
  }
  out.truth = { width_mm: 60, height_mm: 40, edges: 4, representation: '4 standalone lines' };
  out.saved = await eda.pcb_Document.save();
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
