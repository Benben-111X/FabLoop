// 器件 / 焊盘 / 助焊扩展抽取（只读）。
//
// 补的是 extract.json 里那条一直空着的 `components`（"_missing" 里明写着
// 「探针未返回器件」）。没有它，BOM / 贴装坐标 / 钢网开口三件事一件都做不了 ——
// 而这三件事恰好是「能不能贴」的全部依据。
//
// 两个实测过的坑，直接写在取数逻辑里：
//   1. `getState_Name()` 返回的是 `={Value}` 这样的**表达式占位符**，不是值。
//      拿它当 BOM 的 Comment 列，整张 BOM 会写满 "={Value}"，而且没人看得出错。
//      真正的值在 `getState_OtherProperty()['Value']`。
//   2. 助焊扩展会出现 `-3937`（mil，等于 -100 mm）这种哨兵值。
//      直接当扩展量用，钢网开口会算成负的。这里原样带回原始值，
//      判定留给 Python（那里有阈值和单测）。
//
// 不 create / modify / delete，不 save。
const out = {};
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const err = (e) => String((e && (e.message || e.stack)) || e).slice(0, 400);

// 取图元集合带少量重试。重试只为应付偶发的慢，**治不了下面这个坑**：
//
//   同一工程被两个会话同时打开时，后开的会话里 `pcb_PrimitiveComponent.getAll()`
//   会抛 `TypeError: Cannot read properties of null (reading 'map')`，重试多久都一样。
//
// 这是对照实验量出来的，不是猜的：独占的新会话等 12 s、零次重试读到 11 个器件；
// 此后再开第二个会话开同一工程，连调 3 次、每次重试 40 s，全是 0；
// 把第二个会话关掉，第一个会话立刻又正常。
// （本文件上一版把同样的报错归因成「文档要 ~30 s 才就绪」—— 那次观察里
//   恰好有另一个会话占着同一工程，归因是错的。）
//
// 所以占用检查放在 Python 那边、开工程**之前**做（tools/drc.py: holding_sessions）；
// 这里万一还是失败，就记进 `failed` 让上层拒绝出产物 —— 绝不「按空集处理」。
// 注意区分两种「空」：**抛错 = 没读到**，**返回 [] / null = 真的没有**。
const safeGet = async (fn, name, tries = 3) => {
  let last = null;
  for (let i = 0; i < tries; i++) {
    try {
      return list(await fn());
    } catch (e) {
      last = e;
      await new Promise((r) => setTimeout(r, 2000));
    }
  }
  out.failed = out.failed || [];
  out.failed.push(`${name} 读不到（重试 ${tries - 1} 次仍抛错）：` + err(last).slice(0, 120));
  return [];
};

// ---- 0. 打开 PCB ----
let opened = false;
try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程：先用 open --path <*.eprj3>');
  out.project = { name: proj.friendlyName, uuid: proj.uuid };
  const found = [];
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (it.pcb && it.pcb.uuid) found.push({ uuid: it.pcb.uuid, name: it.pcb.name });
      const t = String(it.itemType || '').toUpperCase();
      if (t === 'PCB' && it.uuid) found.push({ uuid: it.uuid, name: it.name });
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj.data);
  if (!found.length) {
    for (const p of list(await eda.dmt_Pcb.getAllPcbsInfo())) found.push({ uuid: p.uuid, name: p.name });
  }
  if (!found.length) throw new Error('工程里没有 PCB');
  const tabId = await eda.dmt_EditorControl.openDocument(found[0].uuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  out.pcb = { uuid: found[0].uuid, name: found[0].name };
  opened = true;
} catch (e) { out.error = err(e); }

// ---- 1. 器件 ----
if (opened) {
  try {
    const comps = await safeGet(() => eda.pcb_PrimitiveComponent.getAll(), 'PrimitiveComponent');
    out.components = [];
    for (const c of comps) {
      const g = (m) => { try { return typeof c[m] === 'function' ? c[m]() : null; } catch (e) { return null; } };
      const op = (() => { try { return c.getState_OtherProperty() || {}; } catch (e) { return {}; } })();
      const fp = g('getState_Footprint');
      const rec = {
        id: g('getState_PrimitiveId'),
        designator: g('getState_Designator'),
        // 注意：name 是 `={Value}` 这类表达式，只作诊断用，不进 BOM
        nameExpr: g('getState_Name'),
        layer: g('getState_Layer'),
        x_mil: g('getState_X'),
        y_mil: g('getState_Y'),
        rotation: g('getState_Rotation'),
        lock: g('getState_PrimitiveLock'),
        addIntoBom: g('getState_AddIntoBom'),
        manufacturer: g('getState_Manufacturer'),
        manufacturerId: g('getState_ManufacturerId'),
        supplier: g('getState_Supplier'),
        supplierId: g('getState_SupplierId'),
        footprint: fp && typeof fp === 'object' ? { uuid: fp.uuid, name: fp.name } : null,
        uniqueId: g('getState_UniqueId'),
        props: {
          value: op['Value'] ?? null,
          lcscPartName: op['LCSC Part Name'] ?? null,
          supplierFootprint: op['Supplier Footprint'] ?? null,
          partClass: op['JLCPCB Part Class'] ?? null,
          datasheet: op['Datasheet'] ? true : false,
        },
      };
      out.components.push(rec);
    }
  } catch (e) { out.componentError = err(e); }

  // ---- 2. 全板焊盘（钢网表的基础，独立于器件：板上可能有孤立焊盘）----
  try {
    const pads = await safeGet(() => eda.pcb_PrimitivePad.getAll(), 'PrimitivePad');
    out.pads = pads.map((p) => {
      const rec = { id: null };
      try {
        rec.id = p.getState_PrimitiveId();
        rec.layer = p.getState_Layer();
        rec.padNumber = p.getState_PadNumber();
        rec.net = p.getState_Net();
        rec.x_mil = p.getState_X();
        rec.y_mil = p.getState_Y();
        rec.rotation = p.getState_Rotation();
        rec.pad = p.getState_Pad();               // ['RECT', w, h, r] / ['ELLIPSE', w, h] / …（mil）
        rec.hole = p.getState_Hole ? p.getState_Hole() : null;
        rec.metallization = p.getState_Metallization ? p.getState_Metallization() : null;
        rec.mask = p.getState_SolderMaskAndPasteMaskExpansion();  // 可能含哨兵值
      } catch (e) { rec.error = err(e).slice(0, 120); }
      return rec;
    });
  } catch (e) { out.padError = err(e); }

  // ---- 3. 网络名到焊盘的反查（钢网/BOM 要按器件归堆）----
  try {
    const comps = out.components || [];
    out.pinsByComponent = {};
    for (const c of comps.slice(0, 200)) {
      try {
        const pins = list(await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(c.id));
        out.pinsByComponent[c.designator] = pins.map((p) => {
          try {
            // hole 决定这个件是贴片还是插件 —— 插件件的坐标不该进 SMT 坐标文件
            const hole = p.getState_Hole ? p.getState_Hole() : null;
            return { id: p.getState_PrimitiveId(), padNumber: p.getState_PadNumber(),
                     net: p.getState_Net(), layer: p.getState_Layer(),
                     hole: hole && hole[1] ? hole : null };
          } catch (e) { return null; }
        }).filter(Boolean);
      } catch (e) { /* 单个器件读失败不拖垮全表 */ }
    }
  } catch (e) { out.pinsError = err(e); }
}

return out;
