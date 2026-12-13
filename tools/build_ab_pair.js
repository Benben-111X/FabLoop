// 造 A/B 对照两块板（同一工程，两个 Board），用于打板实测对照。
//
// 单一变量原则：A 与 B 的**唯一**差异是 N12 过孔的盘径。
//   A_ASIS  : 孔 10 mil / 盘 20 mil -> 环宽 5 mil  = 0.1270 mm  （低于标准档 0.13）
//   B_FIXED : 孔 10 mil / 盘 22 mil -> 环宽 6 mil  = 0.1524 mm  （回到标准档内）
// 其余（板框、安装孔、17 个器件、三条走线、另外两个过孔）逐项相同。
// 如果两块板在实物上有任何别的差别，那这张对照表就不能归因。
//
// 几何来源：tools/build_3ph_board.js（器件与走线）+ tools/e4_add_outline_holes.js
// （60 × 50 mm 板框 + 四角 M3）。两处常量在此合并，避免三份副本漂移。
const SYS_LIB = await eda.lib_LibrariesList.getSystemLibraryUuid();
const out = { steps: [], boards: [] };
const note = (k, v) => out.steps.push({ k, v });

const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(4);

const DEV = {
  nmos:  '2944b8debb034f0eb6bfa4303879a4f7',   // AOD4184L  TO-252-2
  ind:   'c35e244fb1184bc9a2c1693bec4c69d3',   // 4.7uH 3A
  shunt: 'c6c0e70bd0f94381a625da781112ecae',   // 0.005R
  conn:  '1dfd3d18fae949d884f3df4a782343d1',   // XH2.54-2P
};

const PLAN = [
  ['Q1', 'nmos',  6000, 20000, { 1: 'GATE_UH', 2: 'VBUS', 3: 'PH_U' }],
  ['Q2', 'nmos',  6000, 26000, { 1: 'GATE_UL', 2: 'PH_U', 3: 'SHUNT_U' }],
  ['L1', 'ind',   9000, 23000, { 1: 'PH_U', 2: 'MOT_U' }],
  ['R1', 'shunt', 9000, 29000, { 1: 'SHUNT_U', 2: 'GND' }],

  ['Q3', 'nmos', 16000, 20000, { 1: 'GATE_VH', 2: 'VBUS', 3: 'PHASE_B' }],
  ['Q4', 'nmos', 16000, 26000, { 1: 'GATE_VL', 2: 'PHASE_B', 3: 'SHUNT_V' }],
  ['L2', 'ind',  19000, 23000, { 1: 'PHASE_B', 2: 'MOT_V' }],
  ['R2', 'shunt', 19000, 29000, { 1: 'SHUNT_V', 2: 'GND' }],

  ['Q5', 'nmos', 26000, 20000, { 1: 'GATE_WH', 2: 'VBUS', 3: 'N12' }],
  ['Q6', 'nmos', 26000, 26000, { 1: 'GATE_WL', 2: 'N12', 3: 'N13' }],
  ['L3', 'ind',  29000, 23000, { 1: 'N12', 2: 'MOT_W' }],
  ['R3', 'shunt', 29000, 29000, { 1: 'N13', 2: 'GND' }],

  ['L4', 'ind',  11000, 36000, { 1: 'VBUS_IN', 2: 'VBUS' }],
  ['Q7', 'nmos', 16000, 36000, { 1: 'GND', 2: 'VBUS_IN', 3: 'VBUS' }],

  // 连接器从 42000 内移到 40000（原始网格值，乘 SCALE 后约 -1 mm）：
  // 该封装的顶层焊盘中心距元件中心 3.5 mm、半高 2 mm；放在 42000 时
  // 焊盘外沿到 Y=50.839 mm，越过 60×50 板框 0.839 mm。
  // Gerber 板框包含检查在导出的制造文件里抓到了这一点。
  ['CN1', 'conn', 6000, 40000, { 1: 'VBUS_IN', 2: 'GND' }],
  ['CN2', 'conn', 12000, 40000, { 1: 'MOT_U', 2: 'MOT_V' }],
];

// 走线真值：网名 / 线宽(mil) / 孔(mil) / 盘(mil)
// 盘径 = 2 × 孔径时环宽 = 孔径/2，这是上一轮无意留下的口径，A 版照抄。
const STEPS = [
  { net: 'PH_U',    width: 80, drill: 16, pad: 32 },
  { net: 'PHASE_B', width: 60, drill: 12, pad: 24 },
  { net: 'N12',     width: 40, drill: 10, pad: 20 },   // ← A/B 的唯一差异点
];

const SCALE = 0.05;
const OFF_X = 5 / 0.0254;
const OFF_Y = -8 / 0.0254;
const place = (v) => Math.round(v * SCALE);

// 板框 / 安装孔
const W = mm(60), H = mm(50), INSET = mm(5), HPAD = mm(6.0), HDRILL = mm(3.2);

// 打开文档并**等到真的就绪**。
// 坑：`getDocumentReadyState()` 必须传 documentUuid 或 tabId，不传时恒返回
// 'notLoaded' 且不报错 —— 早期代码正是这么写的，于是「等就绪」等于没等。
// 正确做法是接 openDocument 返回的 tabId，配合 waitForDocumentReady。
const openPcb = async (uuid) => {
  const tabId = await eda.dmt_EditorControl.openDocument(uuid);
  if (!tabId) return false;
  return await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
};

const buildOne = async (tag, n12PadMil) => {
  const rec = { tag, n12_pad_mil: n12PadMil, steps: [] };
  const log = (k, v) => rec.steps.push({ k, v });

  // 板框：闭合折线（层 11）。
  // 多边形源的 (x, y) 数值就是图元坐标，**不取反**。
  // 这里原来按 NOTES 第 11 条（已作废）对 Y 取反，结果板框被画到了 Y∈[-H, 0]，
  // 而孔和焊盘在 Y∈[0, H] —— 导出的 Gerber 里板框和焊盘关于 X 轴镜像，
  // 焊盘全在板外。解析器那时也取反，两头抵消，报告里看不出来。
  const pts = [0, 0, W, 0, W, H, 0, H, 0, 0];
  const src = [];
  for (let i = 0; i < pts.length; i += 2) {
    if (i) src.push('L');
    src.push(pts[i], pts[i + 1]);
  }
  const poly = await eda.pcb_PrimitivePolyline.create(
    '', 11, eda.pcb_MathPolygon.createPolygon(src), mm(0.2), false);
  log('outline', poly && poly.getState_PrimitiveId());

  for (const [nm, x, y] of [
    ['H1', INSET, INSET], ['H2', W - INSET, INSET],
    ['H3', INSET, H - INSET], ['H4', W - INSET, H - INSET],
  ]) {
    const p = await eda.pcb_PrimitivePad.create(
      12, nm, x, y, 0, ['ELLIPSE', HPAD, HPAD], '', ['ROUND', HDRILL],
      0, 0, 0, false, 0);
    log('hole:' + nm, p && p.getState_PrimitiveId());
  }

  // 器件
  let placedN = 0, padN = 0;
  for (const [des, kind, gx, gy, netMap] of PLAN) {
    const uuid = DEV[kind];
    if (!uuid) { log('skip:' + des, 'no uuid'); continue; }
    const x = place(gx) + Math.round(OFF_X);
    const y = place(gy) + Math.round(OFF_Y);
    let comp;
    try {
      comp = await eda.pcb_PrimitiveComponent.create({ libraryUuid: SYS_LIB, uuid }, 1, x, y, 0, false);
    } catch (e) { log('create-fail:' + des, String(e).slice(0, 90)); continue; }
    const primId = comp.getState_PrimitiveId();
    await eda.pcb_PrimitiveComponent.modify(primId, { designator: des });
    const pins = (await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(primId)) || [];
    placedN += 1;
    padN += pins.length;
    for (const [pn, net] of Object.entries(netMap)) {
      const pad = pins.find((p) => String(p.padNumber) === String(pn));
      if (!pad) { log('pad-missing:' + des + '.' + pn, null); continue; }
      try { await eda.pcb_PrimitivePad.modify(pad.primitiveId, { net }); }
      catch (e) { log('net-fail:' + des + '.' + pn, String(e).slice(0, 80)); }
    }
  }
  rec.components = placedN;
  rec.pads = padN;

  // 走线 + 过孔
  const yLine = place(40000) + Math.round(OFF_Y);
  rec.vias = [];
  for (const s of STEPS) {
    const padMil = s.net === 'N12' ? n12PadMil : s.pad;
    await eda.pcb_PrimitiveLine.create(s.net, 1,
      place(20000) + Math.round(OFF_X), yLine,
      place(26000) + Math.round(OFF_X), yLine, s.width, false);
    await eda.pcb_PrimitiveVia.create(s.net,
      place(22000) + Math.round(OFF_X), place(41000) + Math.round(OFF_Y),
      s.drill, padMil);
    rec.vias.push({
      net: s.net,
      drill_mil: s.drill, pad_mil: padMil,
      ring_mm: +((padMil - s.drill) / 2 * 0.0254).toFixed(4),
      width_mm: +(s.width * 0.0254).toFixed(4),
    });
  }

  // 丝印：板名 + 环宽。两块板长得一样，混起来实验就废了 —— 必须能一眼分开。
  // 层 3 = 顶层丝印；参数顺序见 PCB_PrimitiveString.create。
  const n12 = rec.vias.find((v) => v.net === 'N12');
  const labels = [
    [mm(22), mm(3.0),  tag,                       70, 9],
    [mm(22), mm(5.2),  'N12 RING ' + n12.ring_mm.toFixed(3) + 'mm', 42, 6],
    [mm(22), mm(6.8),  'AB PAIR / SINGLE VARIABLE: VIA PAD',        34, 5],
  ];
  for (const [x, y, text, fs, lw] of labels) {
    try {
      await eda.pcb_PrimitiveString.create(3, x, y, text, 'default', fs, lw, 3, 0, false, 0, false, false);
    } catch (e) { log('text-fail:' + text, String(e).slice(0, 80)); }
  }

  rec.saved = await eda.pcb_Document.save();
  return rec;
};

try {
  // 现有 PCB（工程模板带来的 Board1/PCB1）= A 版
  const before = await eda.dmt_Board.getAllBoardsInfo() || [];
  if (!before.length) throw new Error('工程里没有板');
  const first = before[0];
  if (!(await openPcb(first.pcb.uuid))) throw new Error('PCB 打开超时');
  // 板名要能自我描述：两块板长得几乎一样，板名是唯一可靠的身份来源。
  await eda.dmt_Board.modifyBoardName(first.name, 'AB_ASIS');
  out.boards.push(await buildOne('A_ASIS', 20));
  out.boards[0].board = 'AB_ASIS/' + first.pcb.name;
  out.boards[0].pcbUuid = first.pcb.uuid;

  // 新建第二块板 = B 版
  await eda.dmt_Board.createBoard();
  let boards = [];
  for (let i = 0; i < 40; i++) {
    boards = await eda.dmt_Board.getAllBoardsInfo() || [];
    if (boards.length >= 2) break;
    await new Promise((r) => setTimeout(r, 500));
  }
  const second = boards.find((b) => b.pcb && b.pcb.uuid !== first.pcb.uuid);
  if (!second) throw new Error('createBoard 后找不到第二块板');
  await eda.dmt_Board.modifyBoardName(second.name, 'AB_FIXED');
  if (!(await openPcb(second.pcb.uuid))) throw new Error('第二块 PCB 打开超时');
  out.boards.push(await buildOne('B_FIXED', 22));
  out.boards[1].board = second.name + '/' + second.pcb.name;
  out.boards[1].pcbUuid = second.pcb.uuid;

  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
