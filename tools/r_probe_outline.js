// 探针：矩形模式（R）板框到底在哪 —— 让平台自己说，不靠我解析。
//
// 起因：555 原板的板框是 R 模式。修完「矩形缺闭合边」之后板框能闭合了，
// 但拿到的 bbox 和器件坐标对不上 —— X 方向居中，Y 方向全部落在框外约 17 mm。
// 要么是 R 模式的 y 含义和我按文档字面理解的不一样，要么这块板真画偏了。
//
// 办法：`pcb_MathPolygon.discretize()` 是平台自己的离散化，
// 把同一个矩形分别用 R 和 L 写出来，比较两者离散化后的点 —— 同一个几何、
// 两种写法，结果不同就说明两种模式的坐标系不同。再看 555 真实板框的离散化结果。
//
// 纯只读：不 create / modify / delete，不 save；discretize 只做计算。
const out = { steps: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const err = (e) => String((e && (e.message || e.stack)) || e).slice(0, 300);
const extent = (pts) => {
  if (!pts.length) return null;
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  return { x: [Math.min(...xs), Math.max(...xs)], y: [Math.min(...ys), Math.max(...ys)], n: pts.length };
};
const disc = (src) => {
  const poly = eda.pcb_MathPolygon.createPolygon(src);
  if (!poly) throw new Error('createPolygon 返回 undefined：' + JSON.stringify(src));
  const pts = list(eda.pcb_MathPolygon.discretize(poly));
  return pts.map((p) => ({ x: p.x, y: p.y, keys: undefined }));
};

// ---- 0. 文档 ----
try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程');
  out.project = { name: proj.friendlyName };
  const found = [];
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (it.pcb && it.pcb.uuid) found.push(it.pcb.uuid);
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj.data);
  if (!found.length) throw new Error('工程里没有 PCB');
  const tabId = await eda.dmt_EditorControl.openDocument(found[0]);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
} catch (e) { out.doc_error = err(e); }

// ---- 1. 纯计算：同一个矩形，R 与 L 两种写法 ----
// 期望（若 R 的 x,y 是左上角、与 L 同坐标系）：两者都落在 x∈[1000,1500], y∈[1000,1300]
const R_SRC = ['R', 1000, 1000, 500, 300, 0, 0];
const L_SRC = ['L', 1000, 1000, 'L', 1500, 1000, 1500, 1300, 1000, 1300, 1000, 1000];
try {
  const rp = disc(R_SRC), lp = disc(L_SRC);
  out.steps.push({ k: 'R 构造矩形', v: { src: R_SRC, extent: extent(rp), first3: rp.slice(0, 3) } });
  out.steps.push({ k: 'L 构造矩形', v: { src: L_SRC, extent: extent(lp), first3: lp.slice(0, 3) } });
  out.steps.push({ k: 'R 读回源', v: list(eda.pcb_MathPolygon.createPolygon(R_SRC).getSource()) });
  out.steps.push({ k: 'R 的 BBox 宽高', v: [
    eda.pcb_MathPolygon.calculateWidth(R_SRC), eda.pcb_MathPolygon.calculateHeight(R_SRC)] });
} catch (e) { out.steps.push({ k: '构造对照_error', v: err(e) }); }

// ---- 2. 555 真实板框：原文 + 平台离散化 ----
try {
  const pls = list(await eda.pcb_PrimitivePolyline.getAll());
  const on11 = pls.filter((p) => { try { return p.getState_Layer() === 11; } catch (e) { return false; } });
  out.outlineCount = on11.length;
  out.realOutline = on11.map((pl) => {
    const rec = {};
    try {
      rec.id = pl.getState_PrimitiveId();
      rec.lineWidth = pl.getState_LineWidth();
      for (const m of ('getState_X', 'getState_Y', 'getState_StartX', 'getState_StartY')) {
        try { rec[m] = typeof pl[m] === 'function' ? pl[m]() : '<无此方法>'; } catch (e) { rec[m] = '<抛错>'; }
      }
      const g = pl.getState_Polygon();
      rec.source = g.getSource();
      rec.discretized = extent(disc(rec.source));
    } catch (e) { rec.error = err(e); }
    return rec;
  });
} catch (e) { out.realOutline_error = err(e); }

// ---- 3. 参照物：器件、焊盘、走线的坐标范围（它们之间要自洽） ----
try {
  const comps = list(await eda.pcb_PrimitiveComponent.getAll());
  out.components = extent(comps.map((c) => ({ x: c.getState_X(), y: c.getState_Y() })));
  const pads = list(await eda.pcb_PrimitivePad.getAll());
  out.pads = extent(pads.map((p) => ({ x: p.getState_X(), y: p.getState_Y() })));
  const lines = list(await eda.pcb_PrimitiveLine.getAll());
  const lp = [];
  for (const l of lines) lp.push({ x: l.getState_StartX(), y: l.getState_StartY() },
                                  { x: l.getState_EndX(), y: l.getState_EndY() });
  out.lines = { count: lines.length, extent: extent(lp) };
  const texts = list(await eda.pcb_PrimitiveString.getAll());
  out.strings = { count: texts.length, extent: extent(texts.map((t) => ({ x: t.getState_X(), y: t.getState_Y() }))) };
} catch (e) { out.ref_error = err(e); }

out.ok = true;
return out;
