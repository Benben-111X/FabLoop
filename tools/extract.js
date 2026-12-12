// E1 叠层抽取（只读）。
// 由 `lceda-pro invoke --code-file` 当作函数体执行，所以顶层可以 return。
//
// 硬约束（AC-T05-5）：本文件不得出现 create( / modify( / delete(，
// tests/test_extract.py 会 grep 这一条。**只读**是这份文档对用户的承诺。
//
// 设计取舍：这里只做「把平台对象拍平成纯 JSON」，不做任何单位换算和判定。
// 换算与自洽校验放在 Python（tools/extract.py），因为那是必须能单测的部分。
const out = { ok: false, steps: [], warnings: [] };
const note = (k, v) => out.steps.push({ k, v });

try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程：先用 open --path <*.eprj3> 打开');
  out.project = {
    uuid: proj.uuid,
    name: proj.friendlyName,
    itemType: proj.itemType,
  };

  // ---- 找 PCB 文档 ----
  // proj.data 里混着 Schematic / PCB / Board / Panel 四类项；
  // Board 项把下属 PCB 挂在 .pcb 上，PCB 项自己就是文档。两种都收。
  const found = [];
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (it.pcb && it.pcb.uuid) {
        found.push({ boardName: it.name, pcbUuid: it.pcb.uuid, pcbName: it.pcb.name });
      } else if (it.itemType === 'PCB' && it.uuid) {
        found.push({ boardName: it.parentBoardName, pcbUuid: it.uuid, pcbName: it.name });
      }
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj.data);

  const seen = {};
  const pcbs = found.filter((p) => (seen[p.pcbUuid] ? false : (seen[p.pcbUuid] = true)));
  out.pcbs = pcbs;
  note('pcbCount', pcbs.length);
  if (!pcbs.length) throw new Error('工程内没有 PCB 文档');

  const target = pcbs[0];
  if (pcbs.length > 1) {
    out.warnings.push('工程内有 ' + pcbs.length + ' 块 PCB，本次只抽第一块：' + target.boardName);
  }
  out.board = target;

  // ---- 打开 PCB 文档 ----
  const tabId = await eda.dmt_EditorControl.openDocument(target.pcbUuid);
  note('tabId', tabId);

  // 不用 waitForDocumentReady：无头下它可能永不 resolve（R0 踩过）。
  let ready = null;
  for (let i = 0; i < 60; i++) {
    ready = await eda.dmt_EditorControl.getDocumentReadyState();
    if (ready === true || ready === 'ready' || ready === 1) break;
    await new Promise((r) => setTimeout(r, 250));
  }
  note('readyState', ready);

  // ---- 叠层（E1）----
  const st = await eda.pcb_Layer.getStackup();
  if (!st) {
    out.stackup = null;
    out.warnings.push('getStackup 返回空：该 PCB 可能未配置叠层');
  } else {
    out.stackup = {
      // unit 原样带回来，不在 JS 里解释它 —— 它报的是「显示单位」，
      // 不是「存储单位」，这层判断留给 Python（见 model/units.py）
      unit: st.unit,
      totalThickness: st.totalThickness,
      layers: (st.layers || []).map((l) => ({
        layerId: l.layerId,
        layerName: l.layerName,
        layerType: l.layerType,
        kind: l.kind,
        material: l.material,
        thickness: l.thickness,
        permittivity: l.permittivity,
        lossTangent: l.lossTangent,
        isKeepIsland: l.isKeepIsland,
        zIndex: l.zIndex,
      })),
    };
    note('layerCount', out.stackup.layers.length);
  }

  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
