// 造一块「几何真值已知」的板，专门验 E4（板框 / 安装孔 / 连接器）。
//
// 只在**全新工程**里跑（先跑 e4_new_project.js 拿新 uuid），用完即删。
//
// 真值设计：
//   板框      60.00 × 40.00 mm 矩形，左下角 (2000, 2000) mil
//   安装孔    M3，钻孔 3.2 mm，焊盘 6.0 mm，非金属化（NPTH），四角各一
//             孔心距板边 4.0 mm → 焊盘外缘距板边 6.0/2 后 = 1.0 mm
//   连接器    CN1/CN2，各 2 pin
//   外加一个**金属化**过孔焊盘（接 GND，0.8 mm 孔），用来验
//             「安装孔 ≠ 所有带孔的焊盘」——金属化 + 有网络的不该算安装孔
//
// 坐标：pcb_MathPolygon 的多边形源，(x, y) 数值就是图元坐标，**不取反**。
// 原先这里写着「多边形源是 SVG 坐标系要取反」（NOTES 第 11 条，已作废）——
// 照此造出来的板，Gerber 里板框在 Y 负侧、孔在 Y 正侧，孔全在板外。

const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));

const MM = 1 / 0.0254;            // mm -> mil，只在本脚本里用（临时几何，不进产品代码）
const mm = (v) => +(v * MM).toFixed(4);

const X0 = 2000, Y0 = 2000;
const W = mm(60), H = mm(40);     // 2362.2047 × 1574.8031 mil
const INSET = mm(4);              // 孔心距板边 4 mm
const DRILL = mm(3.2), PAD = mm(6.0);

// 四角安装孔（笛卡尔坐标）
const HOLES = [
  ['H1', X0 + INSET, Y0 + INSET],
  ['H2', X0 + W - INSET, Y0 + INSET],
  ['H3', X0 + INSET, Y0 + H - INSET],
  ['H4', X0 + W - INSET, Y0 + H - INSET],
];

try {
  // ---- 用工程自带的 Board1（另建的 Board2 删掉，只留一块板，抽取才不歧义）----
  const boards = list(await eda.dmt_Board.getAllBoardsInfo());
  out.boards_before = boards.map((b) => b && b.name);
  for (const b of boards) {
    if (b && b.name && b.name !== 'Board1') {
      try { await eda.dmt_Board.deleteBoard(b.name); note('deletedBoard', b.name); } catch (e) { note('deleteBoardFail:' + b.name, String(e).slice(0, 80)); }
    }
  }
  const info = await eda.dmt_Board.getBoardInfo('Board1');
  const pcbUuid = info && info.pcb && info.pcb.uuid;
  note('pcbUuid', pcbUuid);
  if (!pcbUuid) throw new Error('Board1 没有 PCB 文档');

  const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
  note('tabId', tabId);
  for (let i = 0; i < 40; i++) {
    const s = await eda.dmt_EditorControl.getDocumentReadyState();
    if (s === true || s === 'ready' || s === 1) { note('ready', s); break; }
    await new Promise((r) => setTimeout(r, 250));
  }

  // ---- 板框：闭合折线，画在板框层（11）----
  // Y 不取反（数值即图元坐标）；首尾同点显式闭合，不依赖平台自动闭合
  const pts = [X0, Y0, X0 + W, Y0, X0 + W, Y0 + H, X0, Y0 + H, X0, Y0];
  const src = [];
  for (let i = 0; i < pts.length; i += 2) {
    if (i) src.push('L');
    src.push(pts[i], pts[i + 1]);
  }
  const polygon = eda.pcb_MathPolygon.createPolygon(src);
  const poly = await eda.pcb_PrimitivePolyline.create('', 11, polygon, mm(0.2), false);
  note('outlinePrimId', poly && poly.getState_PrimitiveId());

  // ---- 安装孔：多层焊盘 + 圆孔 + 非金属化 + 无网络 ----
  for (const [name, x, y] of HOLES) {
    const p = await eda.pcb_PrimitivePad.create(
      12, name, x, y, 0, ['ELLIPSE', PAD, PAD], '', ['ROUND', DRILL],
      0, 0, 0, false, 0);
    note('hole:' + name, p && p.getState_PrimitiveId());
  }

  // ---- 对照物：金属化过孔焊盘（有网络、金属化）——不该被算成安装孔 ----
  const pth = await eda.pcb_PrimitivePad.create(
    12, 'TP1', X0 + mm(20), Y0 + mm(10), 0,
    ['ELLIPSE', mm(1.6), mm(1.6)], 'GND', ['ROUND', mm(0.8)], 0, 0, 0, true, 0);
  note('pthPad', pth && pth.getState_PrimitiveId());

  // ---- 连接器 CN1 / CN2 ----
  const sysLib = await eda.lib_LibrariesList.getSystemLibraryUuid();
  const CONN = '1dfd3d18fae949d884f3df4a782343d1';   // XH2.54-2P
  const CONNS = [
    ['CN1', X0 + mm(12), Y0 + mm(6), { 1: 'VBUS_IN', 2: 'GND' }],
    ['CN2', X0 + mm(30), Y0 + mm(6), { 1: 'MOT_U', 2: 'MOT_V' }],
  ];
  out.connectors = [];
  for (const [des, x, y, netMap] of CONNS) {
    const c = await eda.pcb_PrimitiveComponent.create({ libraryUuid: sysLib, uuid: CONN }, 1, x, y, 0, false);
    const primId = c.getState_PrimitiveId();
    await eda.pcb_PrimitiveComponent.modify(primId, { designator: des });
    const pins = list(await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(primId));
    const rec = { des, primId, pins: pins.length, nets: [] };
    for (const [pn, net] of Object.entries(netMap)) {
      const pad = pins.find((p) => String(p.padNumber) === String(pn));
      if (!pad) continue;
      try { await eda.pcb_PrimitivePad.modify(pad.primitiveId, { net }); rec.nets.push(pn + '=' + net); } catch (e) { rec.nets.push(pn + '!'); }
    }
    out.connectors.push(rec);
  }

  // ---- 读回：确认写进去的东西原样在 ----
  const outline = list(await eda.pcb_PrimitivePolyline.getAll())
    .map((p) => ({ layer: p.getState_Layer(), w: p.getState_LineWidth(),
                   src: p.getState_Polygon() && p.getState_Polygon().getSource() }));
  const pads = list(await eda.pcb_PrimitivePad.getAll()).map((p) => ({
    layer: p.getState_Layer(), num: p.getState_PadNumber(), x: p.getState_X(), y: p.getState_Y(),
    pad: p.getState_Pad(), hole: p.getState_Hole(), metal: p.getState_Metallization(),
    type: p.getState_PadType(), net: p.getState_Net(),
  }));
  out.readback = { outline, pads, padCount: pads.length };

  out.truth = {
    width_mm: 60, height_mm: 40, origin_mil: [X0, Y0],
    holes: HOLES.map(([n, x, y]) => ({ designator: n, x_mil: x, y_mil: y,
      drill_mm: 3.2, pad_mm: 6.0, npth: true, edge_clearance_mm: 1.0 })),
    connectors: ['CN1', 'CN2'],
    decoy: { designator: 'TP1', net: 'GND', drill_mm: 0.8, plated: true },
  };

  out.saved = await eda.pcb_Document.save();
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
