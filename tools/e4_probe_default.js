// E4 探针 A：新建板后「默认有什么」——板框在哪、什么类、安装孔什么形态。
// 只读地看，不写任何几何（建板本身是写，但那是在全新工程里）。
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const st = (o, m) => { try { const f = o && o[m]; return typeof f === 'function' ? f.call(o) : null; } catch (e) { return null; } };

try {
  const boardName = await eda.dmt_Board.createBoard();
  note('createBoard', boardName);
  if (!boardName) throw new Error('createBoard 返回 undefined（无头裸编辑器？）');
  const info = await eda.dmt_Board.getBoardInfo(boardName);
  out.boardInfo = info;
  const pcbUuid = info && info.pcb && info.pcb.uuid;
  note('pcbUuid', pcbUuid);

  const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
  note('tabId', tabId);
  for (let i = 0; i < 40; i++) {
    const s = await eda.dmt_EditorControl.getDocumentReadyState();
    if (s === true || s === 'ready' || s === 1) { note('ready', s); break; }
    await new Promise((r) => setTimeout(r, 250));
  }

  // 画布上到底有哪些层：板框层与机械层的 id 要实测确认
  const layers = list(await eda.pcb_Layer.getAllLayers());
  out.layers = layers.map((l) => ({
    id: st(l, 'getState_LayerId') ?? l.layerId ?? l.id,
    name: st(l, 'getState_LayerName') ?? l.layerName ?? l.name,
    type: st(l, 'getState_LayerType') ?? l.layerType ?? null,
  }));

  const dumpLine = (x) => ({ layer: st(x, 'getState_Layer'), net: st(x, 'getState_Net'),
    x1: st(x, 'getState_StartX'), y1: st(x, 'getState_StartY'),
    x2: st(x, 'getState_EndX'), y2: st(x, 'getState_EndY'),
    w: st(x, 'getState_LineWidth') });
  out.lines = list(await eda.pcb_PrimitiveLine.getAll()).map(dumpLine);
  out.arcs = list(await eda.pcb_PrimitiveArc.getAll()).map(dumpLine);
  out.polylines = list(await eda.pcb_PrimitivePolyline.getAll()).map((p) => {
    let src = null;
    try { const g = p.getState_Polygon(); src = g && g.getSource ? g.getSource() : null; } catch (e) { src = 'err:' + e; }
    return { layer: st(p, 'getState_Layer'), net: st(p, 'getState_Net'), w: st(p, 'getState_LineWidth'), src };
  });
  out.pads = list(await eda.pcb_PrimitivePad.getAll()).map((p) => ({
    layer: st(p, 'getState_Layer'), num: st(p, 'getState_PadNumber'),
    x: st(p, 'getState_X'), y: st(p, 'getState_Y'),
    pad: st(p, 'getState_Pad'), hole: st(p, 'getState_Hole'),
    metal: st(p, 'getState_Metallization'), type: st(p, 'getState_PadType'),
    net: st(p, 'getState_Net'),
  }));
  // 有没有别的「孔」类图元
  out.regions = list(await eda.pcb_PrimitiveRegion.getAll()).length;
  out.counts = { lines: out.lines.length, arcs: out.arcs.length,
                 polylines: out.polylines.length, pads: out.pads.length };
  out.saved = await eda.pcb_Document.save();
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
