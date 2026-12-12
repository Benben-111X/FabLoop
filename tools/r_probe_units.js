// 探针第三轮：单位与量化。
//
// 第二轮结果：改盘径成功、改线宽成功，但改孔径后孔变成了「跟盘径一样大」（0.5994 mm）。
// 唯一说得通的解释是**两个 setter 的单位不同**：
//   setState_Pad  吃 mil（传 23.622 得到 0.5994 mm）
//   setState_Hole 吃 mm（传 11.811 被当成 11.811 mm，大于盘径 → 被钳到盘径）
// 这个必须实测钉死，猜错了修复会把板子改坏。
//
// 顺带验：平台对尺寸的量化网格到底是多粗。0.6 mm 存进去回读是 0.5994，
// 差 0.0006 —— 如果目标是「孔环 ≥ 0.130 mm」，量化可能把修复直接抹掉。
const out = { sizes: [], holes: [], notes: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(4);          // mm -> mil
const toMm = (v) => +(v * 0.0254).toFixed(6);    // mil -> mm

try {
  const name = 'FLR_MOD3_' + Date.now();
  await eda.dmt_Project.createProject(name, name, undefined, undefined, '单位与量化探针');
  await new Promise((r) => setTimeout(r, 2500));

  let pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  if (!pcbs.length) {
    await eda.dmt_Pcb.createPcb();
    await new Promise((r) => setTimeout(r, 2500));
    pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  }
  const tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);

  const X0 = 3000, Y0 = 3000;
  const mk = (i) => eda.pcb_PrimitivePad.create(
    1, String(i), X0 + i * 300, Y0, 0,
    ['ELLIPSE', mm(0.5588), mm(0.5588)], 'N' + i, ['ROUND', mm(0.254)],
    0, 0, 0, false, 0);

  // ---------- 1. 量化网格：同一块盘，请求 6 个不同盘径 ----------
  const reqs = [0.60, 0.55, 0.52, 0.51, 0.5588, 0.5650];
  for (let i = 0; i < reqs.length; i++) {
    const pad = await mk(i + 1);
    const id = pad.getState_PrimitiveId();
    const a = pad.toAsync();
    a.setState_Pad(['ELLIPSE', mm(reqs[i]), mm(reqs[i])]);
    await a.done();
    const ref = await eda.pcb_PrimitivePad.get(id);
    const got = toMm(ref.getState_Pad()[1]);
    out.sizes.push({
      req_mm: reqs[i], got_mm: got, delta_mm: +(got - reqs[i]).toFixed(6),
      got_mil: +(got * MM).toFixed(4),
    });
    await eda.pcb_PrimitivePad.delete(id);
  }

  // ---------- 2. 孔的单位：mm 与 mil 各试一次 ----------
  // 2a. 传 mm 原值（0.30）
  let pad = await mk(31);
  let id = pad.getState_PrimitiveId();
  let a = pad.toAsync();
  a.setState_Hole(['ROUND', 0.30]);
  await a.done();
  let ref = await eda.pcb_PrimitivePad.get(id);
  out.holes.push({ how: 'setState_Hole(0.30) 当作 mm', got_mm: toMm(ref.getState_Hole()[1]) });
  await eda.pcb_PrimitivePad.delete(id);

  // 2b. 传 mil 值（mm(0.30)=11.811）
  pad = await mk(32);
  id = pad.getState_PrimitiveId();
  a = pad.toAsync();
  a.setState_Hole(['ROUND', mm(0.30)]);
  await a.done();
  ref = await eda.pcb_PrimitivePad.get(id);
  out.holes.push({ how: 'setState_Hole(11.811) 当作 mil', got_mm: toMm(ref.getState_Hole()[1]) });
  await eda.pcb_PrimitivePad.delete(id);

  // 2c. 盘径同时给足（0.8 mm），排除「孔大于盘被钳」
  pad = await mk(33);
  id = pad.getState_PrimitiveId();
  a = pad.toAsync();
  a.setState_Pad(['ELLIPSE', mm(0.8), mm(0.8)]);
  a.setState_Hole(['ROUND', mm(0.30)]);
  await a.done();
  ref = await eda.pcb_PrimitivePad.get(id);
  out.holes.push({ how: '盘 0.8 + 孔 mm(0.30)，同一 done',
                   pad_mm: toMm(ref.getState_Pad()[1]),
                   got_mm: toMm(ref.getState_Hole()[1]) });
  await eda.pcb_PrimitivePad.delete(id);

  // 2d. 同步模式：不 toAsync，直接 setState + done
  let syncNote = { how: '同步模式 setState_Hole(0.30)+done' };
  try {
    pad = await mk(34);
    id = pad.getState_PrimitiveId();
    pad.setState_Hole(['ROUND', 0.30]);
    await pad.done();
    ref = await eda.pcb_PrimitivePad.get(id);
    syncNote.pad_mm = toMm(ref.getState_Pad()[1]);
    syncNote.got_mm = toMm(ref.getState_Hole()[1]);
    await eda.pcb_PrimitivePad.delete(id);
  } catch (e) {
    syncNote.err = String((e && e.message) || e).slice(0, 150);
  }
  out.holes.push(syncNote);

  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
