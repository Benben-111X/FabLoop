// 探针 R5：助焊（钢网）扩展的单位与哨兵值。
//
// 已知（R4/R4b，555 原板实测）：
//   22 个焊盘 mask = {2,2,0,0}      —— 阻焊每边 2，助焊 0
//    8 个焊盘 mask = {2,2,-3937,-3937} —— SOP-8（U1）的 8 个脚
// 官方示例里写的是 `{ topSolderMask: 4, topPasteMask: 2 }`，看起来就是 mil。
// 那 -3937 是什么？3937 mil 正好 = 100 mm，这种"整齐"的数字更像**哨兵值**
// 而不是一个负扩展量 —— SOP-8 焊盘只有 0.81 mm 宽，缩 100 mm 等于不存在。
//
// 这个字段直接决定钢网开口尺寸，猜错就是钢网开大一倍或开不出来，
// 所以必须在能随便写坏的地方实测：本探针跑在自建的 FLR_MOD3 垃圾工程上，
// 只造 4 个测试焊盘、回读、删掉，**不 save**。
const out = { cases: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const err = (e) => String((e && (e.message || e.stack)) || e).slice(0, 300);

try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  out.project = proj && proj.friendlyName;
  const found = [];
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (it.pcb && it.pcb.uuid) found.push(it.pcb.uuid);
      if (it.itemType === 'PCB' && it.uuid) found.push(it.uuid);
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj && proj.data);
  // 诊断：这个工程的文档树长什么样（上一版在这里空手而归，得看清结构）
  out.itemTypes = [];
  const dump = (items, d) => {
    for (const it of (items || [])) {
      if (!it || d > 2) continue;
      out.itemTypes.push([d, it.itemType, it.name, it.pcb ? 'hasPcb' : ''].join('|'));
      if (Array.isArray(it.data)) dump(it.data, d + 1);
      if (Array.isArray(it.page)) dump(it.page, d + 1);
    }
  };
  dump(proj && proj.data, 0);
  if (!found.length) {
    const viaApi = list(await eda.dmt_Pcb.getAllPcbsInfo());
    out.viaApi = viaApi.map((p) => p.uuid);
    for (const p of viaApi) found.push(p.uuid);
  }
  if (!found.length) throw new Error('工程里没有 PCB');
  const tabId = await eda.dmt_EditorControl.openDocument(found[0]);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  out.doc = found[0];
} catch (e) { out.doc_error = err(e); }

const X0 = 4000, Y0 = 4000;
const mk = async (i, expansion) => {
  // 尺寸 60 mil 的圆盘（官方示例同款），放在远离板子的位置
  const p = await eda.pcb_PrimitivePad.create(
    1, String(i), X0 + i * 400, Y0, 0, ['ELLIPSE', 60, 60], 'PRB' + i, null,
    0, 0, 0, false, 0, undefined, expansion);
  return p;
};

const cases = [
  ['不传扩展', undefined],
  ['官方示例 {topSolderMask:4, topPasteMask:2}', { topSolderMask: 4, topPasteMask: 2 }],
  ['负值 -2（mil 口径的负扩展）', { topSolderMask: 2, topPasteMask: -2 }],
  ['负值 -0.04（若按 mm 想缩 0.04）', { topSolderMask: 2, topPasteMask: -0.04 }],
  ['零扩展显式传 0', { topSolderMask: 0, topPasteMask: 0 }],
];

for (let i = 0; i < cases.length; i++) {
  const [label, exp] = cases[i];
  const rec = { label, sent: exp ?? null };
  try {
    const p = await mk(i + 1, exp);
    if (!p) { rec.error = 'create 返回空'; out.cases.push(rec); continue; }
    const got = p.getState_SolderMaskAndPasteMaskExpansion();
    rec.readback = got;
    rec.pad = p.getState_Pad();
    // 再 get 一次（新对象），确认不是缓存
    try {
      const id = p.getState_PrimitiveId();
      const ref = await eda.pcb_PrimitivePad.get(id);
      rec.readback_viaGet = ref ? ref.getState_SolderMaskAndPasteMaskExpansion() : null;
      await eda.pcb_PrimitivePad.delete(id);
      rec.cleaned = true;
    } catch (e) { rec.cleanup_error = err(e); }
  } catch (e) { rec.error = err(e); }
  out.cases.push(rec);
}

// 顺便：setState 再读，确认修改路径也一致
try {
  const p = await mk(20, { topSolderMask: 2, topPasteMask: -3 });
  const id = p.getState_PrimitiveId();
  const a = p.toAsync();
  a.setState_SolderMaskAndPasteMaskExpansion({ topSolderMask: 2, topPasteMask: 5 });
  await a.done();
  const ref = await eda.pcb_PrimitivePad.get(id);
  out.setStateCase = { sent: { topPasteMask: 5 }, readback: ref.getState_SolderMaskAndPasteMaskExpansion() };
  await eda.pcb_PrimitivePad.delete(id);
} catch (e) { out.setState_error = err(e); }

out.ok = true;
return out;
