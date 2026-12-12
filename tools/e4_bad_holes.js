// 反面场景（同一块真值板上加料，用完即删）：
//   H5 孔心距板边 3.05 mm、焊盘 6.0 mm -> 焊盘外缘距板边 0.05 mm -> should: hole_near_edge
//   H6 孔心落在板框外 -> should: hole_outside_board
// 目的：验证 model/mech.py 的两种发现不是纸面逻辑，而是真能从平台数据里判出来。
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const MM = 1 / 0.0254;
const mm = (v) => +(v * MM).toFixed(4);

const X0 = 2000, Y0 = 2000, W = mm(60);
const NEAR_INSET = mm(3.05);      // 3.05 - 6.0/2 = 0.05 mm 净距
const PAD = mm(6.0), DRILL = mm(3.2);

try {
  const info = await eda.dmt_Board.getBoardInfo('Board1');
  const pcbUuid = info && info.pcb && info.pcb.uuid;
  await eda.dmt_EditorControl.openDocument(pcbUuid);
  for (let i = 0; i < 40; i++) {
    const s = await eda.dmt_EditorControl.getDocumentReadyState();
    if (s === true || s === 'ready' || s === 1) break;
    await new Promise((r) => setTimeout(r, 250));
  }

  const near = await eda.pcb_PrimitivePad.create(
    12, 'H5', X0 + NEAR_INSET, Y0 + mm(20), 0,
    ['ELLIPSE', PAD, PAD], '', ['ROUND', DRILL], 0, 0, 0, false, 0);
  note('H5', near && near.getState_PrimitiveId());

  const outside = await eda.pcb_PrimitivePad.create(
    12, 'H6', X0 - mm(10), Y0 + mm(20), 0,
    ['ELLIPSE', PAD, PAD], '', ['ROUND', DRILL], 0, 0, 0, false, 0);
  note('H6', outside && outside.getState_PrimitiveId());

  out.truth = {
    H5: { x_mil: X0 + NEAR_INSET, y_mil: Y0 + mm(20), expect_clearance_mm: 0.05 },
    H6: { x_mil: X0 - mm(10), y_mil: Y0 + mm(20), expect: 'outside_board' },
  };
  out.saved = await eda.pcb_Document.save();
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
