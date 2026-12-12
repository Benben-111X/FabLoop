// 造一块「已知真值」的三相驱动板，用来验证 E3 相识别。
// 只在临时工程里跑，用完即删；不触碰任何用户工程。
//
// 设计要点（刻意让三相不整齐，否则测不出聚类）：
//   U 相：网络名 PH_U  / SHUNT_U        —— 规整命名
//   V 相：网络名 PHASE_B / SHUNT_V      —— 另一套命名族，考察名称族识别
//   W 相：网络名 N12 / N13              —— 无意义名，考察 CH1..n 兜底
// 三个诱饵：
//   R4 10kΩ 栅极下拉（R 前缀、连栅极网络）—— 不能当成采样电阻
//   L4 磁珠串在 VBUS 上（L 前缀）—— 没有 MOSFET 跨接，不能算一相
//   Q7 防反接 MOSFET（Q 前缀）—— 没有电感相连，不能算一相
// 线宽/孔径逐相不同，用来验证「相 → 网络 → 最不利值」的绑定没串线。

const sysLib = await eda.lib_LibrariesList.getSystemLibraryUuid();
const out = { parts: {}, steps: [] };

// 兜底：确认有一块 PCB 文档是打开的。不先打开就往画布上放器件，
// 平台会抛「无法创建」而不是「请先打开文档」—— 那种报错最难查。
{
  // 时序坑：`open --path` 之后「工程已加载」不等于「板信息已可读」。
  // 实测 `dmt_Board.getAllBoardsInfo()` 在刚打开时会连续返回空数组（不报错），
  // 而 `dmt_Project.getCurrentProjectInfo().data` 立刻就有树结构。
  // 所以从文档树里找板，getAllBoardsInfo 只作兜底。
  let proj = null;
  for (let i = 0; i < 60; i++) {
    proj = await eda.dmt_Project.getCurrentProjectInfo();
    if (proj && proj.data) break;
    await new Promise((r) => setTimeout(r, 250));
  }
  if (!proj) throw new Error('没有打开的工程');

  let pcbUuid = null, boardName = null, pcbName = null;
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (!pcbUuid && it.pcb && it.pcb.uuid) {
        pcbUuid = it.pcb.uuid; boardName = it.name; pcbName = it.pcb.name;
      }
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj.data);
  if (!pcbUuid) {
    for (let i = 0; i < 20 && !pcbUuid; i++) {
      const boards = (await eda.dmt_Board.getAllBoardsInfo()) || [];
      const b = boards.find((x) => x && x.pcb && x.pcb.uuid);
      if (b) { pcbUuid = b.pcb.uuid; boardName = b.name; pcbName = b.pcb.name; break; }
      await new Promise((r) => setTimeout(r, 250));
    }
  }
  if (!pcbUuid) throw new Error('工程里没有板：先 createBoard');

  await eda.dmt_EditorControl.openDocument(pcbUuid);
  for (let i = 0; i < 40; i++) {
    const s = await eda.dmt_EditorControl.getDocumentReadyState();
    if (s === true || s === 'ready' || s === 1) break;
    await new Promise((r) => setTimeout(r, 250));
  }
  out.steps.push('opened:' + boardName + '/' + pcbName);
}

const DEV = {
  nmos:  '2944b8debb034f0eb6bfa4303879a4f7',   // AOD4184L  TO-252-2  N沟道 40V 50A
  ind:   'c35e244fb1184bc9a2c1693bec4c69d3',   // 4.7uH 3A  IND-SMD_L7.3
  shunt: 'c6c0e70bd0f94381a625da781112ecae',   // 0.005R    RES-SMD_L15.2-W7.5
  conn:  '1dfd3d18fae949d884f3df4a782343d1',   // XH2.54-2P CONN-SMD_2P
};

const PLAN = [
  // 位号   器件     x       y      焊盘→网络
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

  // 诱饵
  ['L4', 'ind',  11000, 36000, { 1: 'VBUS_IN', 2: 'VBUS' }],
  ['Q7', 'nmos', 16000, 36000, { 1: 'GND', 2: 'VBUS_IN', 3: 'VBUS' }],

  // 接口
  ['CN1', 'conn', 6000, 42000, { 1: 'VBUS_IN', 2: 'GND' }],
  ['CN2', 'conn', 12000, 42000, { 1: 'MOT_U', 2: 'MOT_V' }],
];

// 栅极下拉电阻：系统库里按关键字找一颗 10k，找不到就跳过（不编数据）
let r10k = null;
try {
  const rs = await eda.lib_Device.search('10k 0603', undefined, undefined, undefined, 8, 1);
  r10k = (rs || []).find(x => /RES|0603/i.test(x.footprintName || '')) || (rs || [])[0] || null;
} catch (e) { out.steps.push('search 10k failed: ' + String(e).slice(0, 80)); }
if (r10k) PLAN.push(['R4', 'r10k', 9000, 34000, { 1: 'GATE_UH', 2: 'GND' }]);
else out.steps.push('未找到 10k 电阻，诱饵 R4 跳过');

// 布局比例：PLAN 里的坐标是「相对栅格」，不是成品尺寸。
// 直接按 mil 落地会得到一块 760 × 1060 mm 的板 —— 器件全在板框外，
// 尺寸与「安装孔到板边」这类判据全部失去意义。
// 统一缩放 0.05 + 平移，得到一块 60 × 50 mm 的紧凑板（器件与板框自洽）。
const SCALE = 0.05;
const OFF_X = 5 / 0.0254;          // +5 mm
const OFF_Y = -8 / 0.0254;         // -8 mm
const place = (v) => v * SCALE;
out.grid = { scale: SCALE, offset_mil: [Math.round(OFF_X), Math.round(OFF_Y)] };

const placed = [];
for (const [des, kind, gx, gy, netMap] of PLAN) {
  const uuid = kind === 'r10k' ? r10k.uuid : DEV[kind];
  if (!uuid) { out.steps.push(des + ' 无器件 uuid，跳过'); continue; }
  const x = Math.round(place(gx) + OFF_X);
  const y = Math.round(place(gy) + OFF_Y);
  let comp;
  try {
    comp = await eda.pcb_PrimitiveComponent.create({ libraryUuid: sysLib, uuid }, 1, x, y, 0, false);
  } catch (e) { out.steps.push(des + ' create 失败: ' + String(e).slice(0, 90)); continue; }
  const primId = comp.getState_PrimitiveId();
  await eda.pcb_PrimitiveComponent.modify(primId, { designator: des });

  const pins = (await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(primId)) || [];
  const rec = { des, primId, pads: pins.map(p => ({ n: p.padNumber, id: p.primitiveId })), nets: [], missing: [] };
  for (const [pn, net] of Object.entries(netMap)) {
    const pad = rec.pads.find(p => String(p.n) === String(pn));
    if (!pad) { rec.missing.push(pn); continue; }
    try {
      await eda.pcb_PrimitivePad.modify(pad.id, { net });
      rec.nets.push(pn + '=' + net);
    } catch (e) { rec.missing.push(pn + '(net err)'); }
  }
  placed.push(rec);
}
out.placed = placed;

// 逐相不同的线宽与孔径：验证「相 → 网络 → 最不利值」没有串线
const TRUTH = [
  ['PH_U',    80, 16],   // 2.032 mm / 0.4064 mm
  ['PHASE_B', 60, 12],   // 1.524 mm / 0.3048 mm
  ['N12',     40, 10],   // 1.016 mm / 0.2540 mm
];
for (const [net, w, drill] of TRUTH) {
  const y = Math.round(place(40000) + OFF_Y);
  await eda.pcb_PrimitiveLine.create(net, 1, Math.round(place(20000) + OFF_X), y,
                                     Math.round(place(26000) + OFF_X), y, w, false);
  await eda.pcb_PrimitiveVia.create(net, Math.round(place(22000) + OFF_X), Math.round(place(41000) + OFF_Y),
                                    drill, drill * 2);
}
out.truth = TRUTH.map(([net, w, d]) => ({ net, width_mil: w, width_mm: +(w * 0.0254).toFixed(4),
                                           drill_mil: d, drill_mm: +(d * 0.0254).toFixed(4) }));
out.comps = (await eda.pcb_PrimitiveComponent.getAll()).length;
out.lines = (await eda.pcb_PrimitiveLine.getAll()).length;
out.vias = (await eda.pcb_PrimitiveVia.getAll()).length;
out.pads = (await eda.pcb_PrimitivePad.getAll()).length;
out.saved = await eda.pcb_Document.save();
return out;
