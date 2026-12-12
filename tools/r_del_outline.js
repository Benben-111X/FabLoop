// 删掉板框层（11）上的全部折线 —— 只为录「没有板框」的反面载荷。
//
// 不保存：改动只存在于当前会话的内存里，录完载荷关掉会话即可。
// 2026-12-12 重录 tests/data/mech_board_nooutline.json 时用它（旧载荷来自
// 一块板框画反了的板，坐标系修正后必须重录）。
const out = { steps: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
try {
  const pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  if (!pcbs.length) throw new Error('工程里没有 PCB');
  const tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  const pls = list(await eda.pcb_PrimitivePolyline.getAll())
    .filter((p) => { try { return p.getState_Layer() === 11; } catch (e) { return false; } });
  out.deleted = pls.map((p) => p.getState_PrimitiveId());
  if (pls.length) await eda.pcb_PrimitivePolyline.delete(out.deleted);
  const left = list(await eda.pcb_PrimitivePolyline.getAll())
    .filter((p) => { try { return p.getState_Layer() === 11; } catch (e) { return false; } });
  out.leftOnOutlineLayer = left.length;
  out.ok = true;
} catch (e) { out.error = String((e && e.stack) || e); }
return out;
