// R0 单位体系探针 v3：在临时工程里建一块空板，写入已知尺寸图元再读回。
// 只说三件事：
//   1) 叠层用什么单位（stackup.unit / totalThickness，板厚应 ≈1.6）
//   2) 图元几何写 60 读回多少（是否原样保留）
//   3) 两者是否一致（若叠层 mm 而图元 60，则图元恒为 mil，与显示单位无关）
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
let boardName = null;

try {
  boardName = await eda.dmt_Board.createBoard();
  note('createBoard', boardName);
  if (!boardName) throw new Error('createBoard 返回 undefined');

  const info = await eda.dmt_Board.getBoardInfo(boardName);
  out.boardItem = info;
  const pcbUuid = info && info.pcb && info.pcb.uuid;
  note('pcbUuid', pcbUuid);

  const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
  note('tabId', tabId);
  if (!tabId) throw new Error('openDocument 返回 undefined');

  // 不用 waitForDocumentReady（无头下可能永不 resolve），改为轮询
  for (let i = 0; i < 40; i++) {
    const s = eda.dmt_EditorControl.getDocumentReadyState
      ? await eda.dmt_EditorControl.getDocumentReadyState() : 'unknown';
    note('ready[' + i + ']', s);
    if (s === true || s === 'ready' || s === 1) break;
    await new Promise(r => setTimeout(r, 250));
  }

  const st = await eda.pcb_Layer.getStackup();
  out.stackup = {
    unit: st && st.unit,
    totalThickness: st && st.totalThickness,
    layers: ((st && st.layers) || []).map(l => ({
      name: l.layerName, kind: l.kind, thickness: l.thickness,
    })),
  };

  // 官方示例注释：「顶层放置一个圆形贴片焊盘（直径 60mil）」，参数就是 60
  const pad = await eda.pcb_PrimitivePad.create(
    1, '1', 5000, 5000, 0, ['ELLIPSE', 60, 60], '', null, 0, 0, 0, false, 0);
  out.pad = pad ? {
    shape: pad.getState_Pad(),
    x: pad.getState_X(),
    y: pad.getState_Y(),
    layer: pad.getState_Layer(),
  } : null;

  const all = await eda.pcb_PrimitivePad.getAll();
  out.padCount = (all || []).length;
  out.padFromGetAll = (all || []).map(p => ({
    shape: p.getState_Pad(), x: p.getState_X(), y: p.getState_Y(),
  }));
} catch (e) {
  out.error = String((e && e.stack) || e);
} finally {
  try {
    if (boardName) { await eda.dmt_Board.deleteBoard(boardName); out.boardDeleted = true; }
  } catch (e) { out.boardCleanErr = String(e); }
}
return out;
