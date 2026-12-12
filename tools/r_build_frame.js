// R 模式（矩形）板框的语义验证板：让 Gerber 裁决矩形到底画在哪。
//
// 背景：555 原板的板框源是 ["R", 650, -365, 1000, 755, 0, 0]，Gerber 里板框的
// Y 范围是 -1120..-365 mil —— 也就是 (x, y) 是 Y **最大**的角，矩形占 y∈[y-h, y]。
// 但那是 GUI 画的。用 API（createPolygon + Polyline.create）造出来的 R 矩形
// 是不是同一语义，只有再造一块、再导 Gerber 才知道。
//
// 板上内容（坐标全部 mil，故意选能让两种假设给出不同答案的位置）：
//   板框   R, x=1000, y=1000, w=2000, h=1000
//            假设 A（已由 555 的 Gerber 证实）：占 X 1000..3000，Y 0..1000
//            假设 B（文档字面 / 旧解析器）：  占 X 1000..3000，Y 1000..2000
//   孔 IN   (1500, 500)   在假设 A 的板内、假设 B 的板外
//   孔 OUT  (1500, 1500)  在假设 A 的板外、假设 B 的板内
// 两个孔都是非金属化、无网络的多层焊盘，不在板上放任何别的东西。
const out = { steps: [], expect: {} };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));

const mm = (v) => +(v / 0.0254).toFixed(4);      // mm -> mil（仅本脚本构造临时几何）
const PAD = mm(2.0), DRILL = mm(1.0);
const R_SRC = ['R', 1000, 1000, 2000, 1000, 0, 0];

try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程，先 open --path <工程>');
  out.project = { name: proj.friendlyName, uuid: proj.uuid };

  let pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  if (!pcbs.length) {
    await eda.dmt_Pcb.createPcb();
    await new Promise((r) => setTimeout(r, 2500));
    pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  }
  if (!pcbs.length) throw new Error('建不出 PCB');
  const tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  note('opened', tabId);

  // ---- 板框：R 模式矩形 ----
  const polygon = eda.pcb_MathPolygon.createPolygon(R_SRC);
  if (!polygon) throw new Error('createPolygon(R) 返回 undefined');
  const outline = await eda.pcb_PrimitivePolyline.create('', 11, polygon, mm(0.2), false);
  note('outline', outline && outline.getState_PrimitiveId());

  // ---- 两个孔 ----
  for (const [name, x, y] of [['IN', 1500, 500], ['OUT', 1500, 1500]]) {
    const p = await eda.pcb_PrimitivePad.create(
      12, name, x, y, 0, ['ELLIPSE', PAD, PAD], '', ['ROUND', DRILL], 0, 0, 0, false, 0);
    note('pad:' + name, p && p.getState_PrimitiveId());
  }

  // ---- 回读：板框源原文 + 两个孔的实际坐标 ----
  const pls = list(await eda.pcb_PrimitivePolyline.getAll());
  const on11 = pls.filter((p) => { try { return p.getState_Layer() === 11; } catch (e) { return false; } });
  out.readback = {
    outlineSources: on11.map((p) => {
      const g = p.getState_Polygon();
      return g && typeof g.getSource === 'function' ? g.getSource() : null;
    }),
    widthMm: on11.map((p) => eda.pcb_MathPolygon.calculateWidth(p.getState_Polygon().getSource())),
    heightMm: on11.map((p) => {
      const h = eda.pcb_MathPolygon.calculateHeight(p.getState_Polygon().getSource());
      return typeof h === 'number' ? h : h;
    }),
    pads: list(await eda.pcb_PrimitivePad.getAll()).map((p) => ({
      name: p.getState_PadNumber(), x: p.getState_X(), y: p.getState_Y() })),
  };
  // 平台自己算的 BBox 宽高只给尺寸、不给位置 —— 单位也未必是 mil，原样带回
  out.expect = { src: R_SRC, pads_mil: { IN: [1500, 500], OUT: [1500, 1500] } };

  out.saved = await eda.pcb_Document.save();
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
