// 探针：**修改已有图元**的接口叫什么。
//
// 背景：E4/E5 阶段只用到了 create/getAll/getState_*，全是「建」和「读」。
// 要补「原地修复」，必须先能改一块**已经存在**的板子上的对象，
// 而 doc api 里 PCB_Primitive 类只有 findPrimitives / getPrimitivesBBox /
// getPrimitiveBoardLine 三个方法，没有任何 modify 入口。
//
// 本探针在一个**全新工程**里：
//   1. 建 PCB、加一个焊盘和一条折线（拿到活对象）
//   2. 反射出这两个对象上挂的全部方法名（原型链逐层收）
//   3. 把名字里带 set/modify/update 的挑出来，逐个试 `typeof`
//   4. 真去改一次尺寸，再回读，看改没改上
//
// 产物：out/r_probe/modify_api.json
const out = { steps: [], pad_methods: [], line_methods: [], tried: [] };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(4);

// 原型链逐层收方法名。host 对象可能在代理后面，拿不到就返回空数组。
function mnames(obj) {
  const s = new Set();
  let p = obj, depth = 0;
  while (p && depth < 6) {
    try { Object.getOwnPropertyNames(p).forEach((n) => s.add(n)); } catch (e) { /* 忽略 */ }
    p = Object.getPrototypeOf(p);
    depth++;
  }
  return [...s].sort();
}

// 先看对象上直接有没有某方法（含 optional chaining 探测）
function has(obj, name) {
  try { return typeof obj[name] === 'function'; } catch (e) { return false; }
}

try {
  // ---- 1. 全新工程 ----
  const name = 'FLR_MOD_' + Date.now();
  const uuid = await eda.dmt_Project.createProject(
    name, name, undefined, undefined, '原地修复 API 探针');
  if (!uuid) throw new Error('createProject 返回 undefined');
  out.uuid = uuid;
  out.name = name;
  await new Promise((r) => setTimeout(r, 2500));

  // ---- 2. 拿 PCB 文档 ----
  let pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  note('pcbs_at_start', pcbs.map((p) => p.name || p.uuid));
  if (!pcbs.length) {
    // 注意：`createPcb(boardName)` 的 boardName 是「归属哪块板」，不是新板名。
    // 新工程里那块板还不存在，传 'PCB1' 会直接失败且不抛错（返回 undefined）。
    // 不传参 = 游离 PCB，之后 createBoard() 仍会正常建板。
    const created = await eda.dmt_Pcb.createPcb();
    note('createPcb', created || '(undefined)');
    await new Promise((r) => setTimeout(r, 2500));
    pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
    note('pcbs_after_create', pcbs.map((p) => p.name || p.uuid));
  }
  if (!pcbs.length) throw new Error('新工程里既没有 PCB 也建不出来');
  const pcbUuid = pcbs[0].uuid || pcbs[0].documentUuid || pcbs[0].id;
  out.pcb = { name: pcbs[0].name, uuid: pcbUuid };

  // ---- 3. 打开并等就绪（陷阱 21：getDocumentReadyState 必须传参） ----
  const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
  out.tabId = tabId;
  if (tabId) {
    await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
    out.readyState = await eda.dmt_EditorControl.getDocumentReadyState(tabId);
  }

  // ---- 4. 建一个焊盘（带孔，模拟 N12 这种过孔）和一条折线 ----
  const X = 2000, Y = 2000;
  const pad = await eda.pcb_PrimitivePad.create(
    1, '1', X, Y, 0,
    ['ELLIPSE', mm(0.5588), mm(0.5588)], 'N12', ['ROUND', mm(0.254)],
    0, 0, 0, false, 0);
  out.pad_id = pad && pad.getState_PrimitiveId();
  note('pad_created', out.pad_id);
  note('pad_size_before', [pad.getState_PadWidth && pad.getState_PadWidth(),
                           pad.getState_PadHeight && pad.getState_PadHeight(),
                           pad.getState_HoleDiameter && pad.getState_HoleDiameter()]);

  const src = [X, -Y, X + 100, -Y];
  const line = await eda.pcb_PrimitivePolyline.create(
    'N12', 1, eda.pcb_MathPolygon.createPolygon(src), mm(0.4), false);
  out.line_id = line && line.getState_PrimitiveId();
  note('line_created', out.line_id);
  note('line_width_before', line && line.getState_LineWidth && line.getState_LineWidth());

  // ---- 5. 反射方法名 ----
  out.pad_methods = mnames(pad);
  out.line_methods = mnames(line);
  // 静态侧也看一眼：类上有没有 modify/update
  out.pad_class_methods = mnames(eda.pcb_PrimitivePad);

  const cand = (arr) => arr.filter((n) => /^(set|modify|update|edit|resize|change)/i.test(n));
  out.pad_candidates = cand(out.pad_methods);
  out.line_candidates = cand(out.line_methods);

  // ---- 6. 逐个试改：只试「看起来是尺寸/宽度」的 setter ----
  const trySet = async (label, fn) => {
    try {
      const r = await fn();
      out.tried.push({ label, ok: true, ret: r === undefined ? 'undefined' : String(r).slice(0, 80) });
    } catch (e) {
      out.tried.push({ label, ok: false, err: String((e && e.message) || e).slice(0, 160) });
    }
  };

  // 焊盘盘径：常见命名都试一遍，谁成功记谁
  const padSizeNames = ['setState_PadWidth', 'setState_PadSize', 'setState_PadShape',
                        'setState_Width', 'setPadWidth', 'modify', 'update'];
  for (const n of padSizeNames) {
    if (has(pad, n)) {
      out.tried.push({ label: 'pad.has.' + n, ok: true, arity: pad[n].length });
    }
  }
  if (has(pad, 'setState_PadWidth')) {
    await trySet('pad.setState_PadWidth(0.66)', () => pad.setState_PadWidth(mm(0.66)));
  }
  if (has(pad, 'modify')) {
    await trySet('pad.modify({padWidth})', () => pad.modify({ padWidth: mm(0.7) }));
  }

  // 折线宽度
  if (has(line, 'setState_LineWidth')) {
    await trySet('line.setState_LineWidth(0.5)', () => line.setState_LineWidth(mm(0.5)));
  }
  if (has(line, 'modify')) {
    await trySet('line.modify({lineWidth})', () => line.modify({ lineWidth: mm(0.5) }));
  }

  // ---- 7. 回读，看究竟改上没改上 ----
  const pad2 = (list(await eda.pcb_PrimitivePad.getAll())).find(
    (p) => p.getState_PrimitiveId() === out.pad_id);
  const line2 = (list(await eda.pcb_PrimitivePolyline.getAll())).find(
    (p) => p.getState_PrimitiveId() === out.line_id);
  out.readback = {
    pad: pad2 ? { w: pad2.getState_PadWidth && pad2.getState_PadWidth(),
                  h: pad2.getState_PadHeight && pad2.getState_PadHeight(),
                  hole: pad2.getState_HoleDiameter && pad2.getState_HoleDiameter() } : null,
    line: line2 ? { width: line2.getState_LineWidth && line2.getState_LineWidth() } : null,
  };

  // ---- 8. 落下，保证工程可复查 ----
  out.saved = await eda.pcb_Document.save();
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
