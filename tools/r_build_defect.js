// 造一块「缺陷已知」的验证板，专门用来验原地修复能不能真的改对。
//
// 不依赖系统库、不造器件 —— 器件会把「几何是否符合预期」这件事搅浑。
// 只放三样东西，每个数字都写在注释里，便于事后逐项核对：
//
//   板框      60 × 50 mm，闭合折线，板框层 11
//   N12 过孔  孔 10 mil (0.254 mm) / 盘 20 mil (0.508 mm)
//             → 环宽 = (0.508 − 0.254) / 2 = 0.127 mm
//             标准档下限 0.130 mm → 差 0.003 mm，**超差**
//   N12 走线  3.15 mil (0.080 mm)
//             标准档下限 0.100 mm → **超差**
//
// 这两条正好对应预检的两个 code：ring_below_baseline / trace_below_baseline。
// 修复的目标值由 tools/repair.py 算，不在本脚本里写死。
const out = { steps: [], expect: {} };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));

const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(4);      // mm -> mil
const toMm = (v) => +(v * 0.0254).toFixed(6);

try {
  // 不建工程：在**当前已打开的工程**里造板。
  // 本轮实测的坑（NOTES_platform 第 23 条）：`createProject()` 之后在同一个会话里
  // 继续 createPcb / 建图元，图元能拿到 id、`pcb_Document.save()` 也返回 true，
  // 但落盘的 .epcb2 只有 DOCHEAD+META 共 301 字节，一个图元都没有。
  // 必须在 `open --path <新工程>` 起的新会话里造，当前上下文才是那块板。
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程，先 open --path <工程>');
  out.name = proj.friendlyName;
  out.uuid = proj.uuid;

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

  const X0 = 0, Y0 = 0, W = mm(60), H = mm(50);

  // 板框：闭合折线。多边形源数值即图元坐标，Y **不**取反。
  // （原先按 NOTES 第 11 条取反，板框因此被画到 Y∈[-H, 0]，与孔/焊盘镜像；
  //   已造的板需要就地重画板框，见 r_fix_outline.js。）
  const pts = [X0, Y0, X0 + W, Y0, X0 + W, Y0 + H, X0, Y0 + H, X0, Y0];
  const src = [];
  for (let i = 0; i < pts.length; i += 2) {
    if (i) src.push('L');
    src.push(pts[i], pts[i + 1]);
  }
  const outline = await eda.pcb_PrimitivePolyline.create(
    '', 11, eda.pcb_MathPolygon.createPolygon(src), mm(0.2), false);
  note('outline', outline && outline.getState_PrimitiveId());

  // N12 过孔：孔 10 mil / 外径 20 mil → 环 5 mil = 0.127 mm（超差 0.003）
  //
  // 注意对象类型：孔环只从 `pcb_PrimitiveVia` 上算（extract.js 的 `_rings`）。
  // 用 `pcb_PrimitivePad` 造一个「带孔的焊盘」看起来一样，但预检根本看不见它 ——
  // 第一版就栽在这里，tprecheck 报 0 条，差点以为是修复失败。
  // 签名： create(net, x, y, 孔径mil, 外径mil)
  const HX = mm(20), HY = mm(25);
  const via = await eda.pcb_PrimitiveVia.create('N12', HX, HY, mm(0.254), mm(0.508));
  const viaId = via && via.getState_PrimitiveId();
  note('via_N12', viaId);
  const viaDia = via ? via.getState_Diameter() : null;
  const viaHole = via ? via.getState_HoleDiameter() : null;

  // N12 走线：3.15 mil = 0.080 mm，低于 0.100 mm 下限
  // 走线用 `pcb_PrimitiveLine`（不是 Polyline —— Polyline 在铜层是填充多边形，
  // extract 的 `_lines` 只数 Line，用 Polyline 造的「走线」在报告里是 0 条）。
  // 签名： create(net, 层, x1, y1, x2, y2, 线宽mil, 锁定)
  const trace = await eda.pcb_PrimitiveLine.create(
    'N12', 1, HX, HY, HX + mm(20), HY, mm(0.080), false);
  const traceId = trace && trace.getState_PrimitiveId();
  note('trace_N12', traceId);

  out.truth = {
    board_mm: [60, 50],
    via: { pad_mm: viaDia != null ? toMm(viaDia) : null,
           hole_mm: viaHole != null ? toMm(viaHole) : null },
    trace_width_mm: trace ? toMm(trace.getState_LineWidth()) : null,
    via_id: viaId,
    trace_id: traceId,
  };
  out.truth.ring_mm = out.truth.via.pad_mm != null && out.truth.via.hole_mm != null
    ? +(((out.truth.via.pad_mm - out.truth.via.hole_mm) / 2).toFixed(6)) : null;
  out.expect = {
    precheck_should_hit: ['ring_below_baseline', 'trace_below_baseline'],
    floor: { annular_ring_mm: 0.13, trace_width_mm: 0.10 },
  };

  out.saved = await eda.pcb_Document.save();
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
