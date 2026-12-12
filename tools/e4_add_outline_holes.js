// 在**当前打开的板**上补板框与安装孔（供三相案例板复用）。
// 不建工程、不选板：要求调用方已经打开目标 PCB 文档。
//
// 几何：60 × 50 mm 矩形，左下角 (0, 0)，四角 M3 安装孔
//       （钻孔 3.2 mm / 焊盘 6.0 mm / 非金属化），孔心距板边 5 mm
//       → 焊盘外缘到板边 5 - 3 = 2 mm
// 尺寸按 build_3ph_board.js 缩放后的器件范围定：器件 x 12.6~41.8 mm、
// y 17.4~45.3 mm，四角留出的空位刚好放得下安装孔、不与焊盘相碰。
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(4);

const X0 = 0, Y0 = 0, W = mm(60), H = mm(50);
const INSET = mm(5), PAD = mm(6.0), DRILL = mm(3.2);

try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程');

  // 板框：闭合折线（板框层 11）。多边形源用 SVG 坐标，Y 要取反。
  const pts = [X0, Y0, X0 + W, Y0, X0 + W, Y0 + H, X0, Y0 + H, X0, Y0];
  const src = [];
  for (let i = 0; i < pts.length; i += 2) {
    if (i) src.push('L');
    src.push(pts[i], -pts[i + 1]);
  }
  const poly = await eda.pcb_PrimitivePolyline.create(
    '', 11, eda.pcb_MathPolygon.createPolygon(src), mm(0.2), false);
  note('outline', poly && poly.getState_PrimitiveId());

  const HOLES = [
    ['H1', X0 + INSET, Y0 + INSET],
    ['H2', X0 + W - INSET, Y0 + INSET],
    ['H3', X0 + INSET, Y0 + H - INSET],
    ['H4', X0 + W - INSET, Y0 + H - INSET],
  ];
  for (const [name, x, y] of HOLES) {
    const p = await eda.pcb_PrimitivePad.create(
      12, name, x, y, 0, ['ELLIPSE', PAD, PAD], '', ['ROUND', DRILL],
      0, 0, 0, false, 0);
    note('hole:' + name, p && p.getState_PrimitiveId());
  }

  out.truth = { width_mm: 60, height_mm: 50, holes: 4, drill_mm: 3.2, pad_mm: 6.0,
                inset_mm: 5, edge_clearance_mm: 2.0 };
  out.saved = await eda.pcb_Document.save();
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
