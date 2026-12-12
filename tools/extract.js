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
  //
  // 但要**分两档**：Board 底下的 PCB 是「正常挂载」，裸 PCB 项多半是
  // deleteBoard 留下的孤儿（实测：删 Board 只删节点，下属 PCB 被提升到工程根）。
  // 混在一起按遍历顺序取第一块，就可能抽到孤儿板 —— 那样报告里全是空数据，
  // 而工程其实好好的。
  const boarded = [];
  const orphan = [];
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (it.pcb && it.pcb.uuid) {
        boarded.push({ boardName: it.name, pcbUuid: it.pcb.uuid, pcbName: it.pcb.name });
      } else if (it.itemType === 'PCB' && it.uuid) {
        orphan.push({ boardName: null, pcbUuid: it.uuid, pcbName: it.name });
      }
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj.data);

  const seen = {};
  const dedupe = (arr) => arr.filter((p) => (seen[p.pcbUuid] ? false : (seen[p.pcbUuid] = true)));
  const pcbs = dedupe(boarded.concat(orphan));
  out.pcbs = pcbs;
  note('pcbCount', pcbs.length);
  note('pcbBoarded', boarded.length);
  note('pcbOrphan', orphan.length);
  if (!pcbs.length) throw new Error('工程内没有 PCB 文档');
  if (!boarded.length && orphan.length) {
    out.warnings.push('工程里只有 ' + orphan.length + ' 个游离的 PCB 文档（没有挂在 Board 下）：' +
      '可能是删板后留下的孤儿，请确认这就是要检的板。');
  }
  if (boarded.length && orphan.length) {
    out.warnings.push('工程内有 ' + orphan.length + ' 个游离的 PCB 文档（未被任何 Board 引用，' +
      '疑似删板残留），已跳过；本次抽取正常挂载的板。');
  }

  // 选板：优先「当前打开的那块」。
  // 一开始是「永远抽第一块」，但工程里放两块对照板（A/B）时，那等于随机抽 ——
  // 抽到哪块取决于工程树顺序，报告却看不出差别，这是最难发现的一类错。
  // now：调用方用 tools/open_board.js 打开目标板，这里就抽哪块；没有打开的再退回第一块。
  let current = null;
  try {
    const cur = await eda.dmt_Board.getCurrentBoardInfo();
    if (cur && cur.pcb && cur.pcb.uuid) current = cur.pcb.uuid;
  } catch (e) { /* 无打开文档时正常抛错，忽略 */ }
  let target = current ? pcbs.find((p) => p.pcbUuid === current) : null;
  if (target) {
    note('boardSelectedBy', 'current');
  } else {
    target = pcbs[0];
    note('boardSelectedBy', 'first');
    if (pcbs.length > 1) {
      out.warnings.push('工程内有 ' + pcbs.length + ' 块板且当前没有打开的板，' +
        '本次抽第一块：' + (target.boardName || target.pcbName) +
        '。要抽别的板，先用 tools/open_board.js 打开它。');
    }
  }
  out.board = target;

  // 打开 PCB 文档。
  // 注意：`getDocumentReadyState()` 是**带参**接口（documentUuid 或 tabId），
  // 早先无参调用恒返回 'notLoaded'，于是「等就绪」这段实际一直在空转 ——
  // R0 据此得出「无头下 not resolve」的结论，是误判。现在用 tabId + waitForDocumentReady。
  const tabId = await eda.dmt_EditorControl.openDocument(target.pcbUuid);
  note('tabId', tabId);
  let ready = null;
  try {
    ready = await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  } catch (e) {
    ready = 'wait-threw:' + String(e).slice(0, 80);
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

  // ---- 网络与几何（E2）----
  // 策略：每一类图元只 getAll() 一次，在本地按 net 聚合。
  // 不用「逐网络 getAllPrimitivesByNet」：那是 N 次平台调用，
  // 200 个网络的板会慢到不可用，而且每次都要跨进程编组。
  const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
  const state = (obj, method) => {
    try {
      const fn = obj && obj[method];
      return typeof fn === 'function' ? fn.call(obj) : null;
    } catch (e) {
      return null;
    }
  };

  const agg = {};
  const bucket = (net) => {
    const key = net == null ? '' : String(net);
    if (!agg[key]) {
      agg[key] = { lines: 0, vias: 0, pads: 0, pours: 0, min_width: null, drills: [], rings: [] };
    }
    return agg[key];
  };

  const lines = list(await eda.pcb_PrimitiveLine.getAll());
  for (const ln of lines) {
    const b = bucket(state(ln, 'getState_Net'));
    b.lines += 1;
    const w = state(ln, 'getState_LineWidth');
    if (w != null && (b.min_width == null || w < b.min_width)) b.min_width = w;
  }

  const vias = list(await eda.pcb_PrimitiveVia.getAll());
  for (const v of vias) {
    const b = bucket(state(v, 'getState_Net'));
    b.vias += 1;
    const hole = state(v, 'getState_HoleDiameter');
    if (hole != null) b.drills.push(hole);
    // 外径也要：孔环 =（外径 - 孔径）/2，只有孔径算不出环宽。
    // E5 的预检要用它，而 DFM 引擎在标准构建上不可用，只能自己量。
    const dia = state(v, 'getState_Diameter');
    if (hole != null && dia != null) b.rings.push((dia - hole) / 2);
  }

  const pads = list(await eda.pcb_PrimitivePad.getAll());
  for (const p of pads) {
    bucket(state(p, 'getState_Net')).pads += 1;
  }

  // 覆铜：边框与已填充各算一次，is_plane 只看「有没有」不看数量
  for (const cls of ['pcb_PrimitivePour', 'pcb_PrimitivePoured']) {
    for (const pour of list(await eda[cls].getAll())) {
      const b = bucket(state(pour, 'getState_Net'));
      b.pours += 1;
    }
  }

  const names = list(await eda.pcb_Net.getAllNetsName()).map(String);
  const known = {};
  for (const n of names) known[n] = true;
  // 图元里出现的网络名可能不在网表里（未铺铜的孤网、删除残留），也要报出来
  const extra = Object.keys(agg).filter((n) => n && !known[n]);

  out.net_counts = {
    lines: lines.length, vias: vias.length, pads: pads.length,
    nets_in_list: names.length,
  };
  if (extra.length) {
    out.warnings.push(
      '有 ' + extra.length + ' 个网络只出现在图元里、不在网表列表中：' +
      extra.slice(0, 8).join(', ') + (extra.length > 8 ? ' …' : '')
    );
  }

  out.nets = Object.keys(agg).map((name) => ({
    name,
    pins: agg[name].pads,
    lines: agg[name].lines,
    vias: agg[name].vias,
    pours: agg[name].pours,
    min_width: agg[name].min_width,          // 原始单位（mil），换算交给 Python
    drills: agg[name].drills,                // 全部孔径，Python 取最小与去重
    rings: agg[name].rings,                  // 全部孔环宽（已按 (dia-hole)/2 算好，仍是 mil）
  }));

  // ---- 器件（E3）----
  // 为什么连焊盘网络一起读：相识别的本质是「哪些器件被同一个开关网络连在一起」，
  // 所以器件的焊盘→网络映射是 E3 的原料，网表只是它的另一种视图。
  //
  // 只读硬约束：这里用 getAll() + getAllPinsByPrimitiveId()，不碰 create/modify/delete。
  const comps = list(await eda.pcb_PrimitiveComponent.getAll());
  out.components = [];
  const pinIds = {};          // 器件焊盘的图元 id：用来把「板级结构孔」和「器件焊盘孔」分开
  for (const c of comps) {
    if (!c) continue;
    const primId = c.getState_PrimitiveId();
    const fp = c.getState_Footprint() || {};
    const op = c.getState_OtherProperty() || {};
    // 真实板上这两个字段的值是 "={Manufacturer Part}" 这类变量占位符，
    // 不能当型号用 —— 型号在 otherProperty 与 supplierId 里。
    const pads2 = list(await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(primId));
    for (const p of pads2) if (p && p.primitiveId) pinIds[p.primitiveId] = true;
    out.components.push({
      designator: c.getState_Designator() || null,
      name: c.getState_Name() || null,
      footprint: fp.name || null,
      supplierId: c.getState_SupplierId() || null,
      manufacturerId: c.getState_ManufacturerId() || null,
      layer: c.getState_Layer(),
      x: c.getState_X(),
      y: c.getState_Y(),
      rotation: c.getState_Rotation(),
      // 只挑有分类价值的键，整包 otherProperty 有 25+ 键、多数是 3D 模型与营销文案
      props: {
        lcscPartName: op['LCSC Part Name'] || null,
        description: op['Description'] || null,
        type: op['Type'] || null,
        value: op['Value'] || op['Resistance'] || op['Inductance'] || op['Capacitance'] || null,
        idRating: op['Current - Continuous Drain(Id)'] || null,
        vds: op['Drain to Source Voltage'] || null,
        rdsOn: op['RDS(on)'] || null,
      },
      pads: pads2.map((p) => ({
        n: String(p.padNumber),
        net: p.net || '',
        x: p.x,
        y: p.y,
        hole: p.hole || null,
        metallization: p.metallization === true,
        padType: p.padType,
      })),
    });
  }
  note('componentCount', out.components.length);

  // ---- 结构与固定接口（E4）----
  // 只搬事实：板框层上的图元、带孔的焊盘。**不在 JS 里算尺寸** ——
  // 拼接闭合环、算面积、算孔到板边距离都在 model/mech.py，那部分要能单测。
  //
  // 板框层 id = 11（EPCB_LayerId.BOARD_OUTLINE），实测见 tools/e4_probe_default.js。
  const LAYER_OUTLINE = 11;
  const mech = { outline: { layer: LAYER_OUTLINE, polylines: [], lines: [], arcs: [] }, holes: [] };

  for (const pl of list(await eda.pcb_PrimitivePolyline.getAll())) {
    if (state(pl, 'getState_Layer') !== LAYER_OUTLINE) continue;
    let src = null;
    try {
      const g = pl.getState_Polygon();
      src = g && typeof g.getSource === 'function' ? g.getSource() : null;
    } catch (e) { src = null; }
    mech.outline.polylines.push({
      id: state(pl, 'getState_PrimitiveId'),
      width: state(pl, 'getState_LineWidth'),
      source: src,                      // SVG 坐标系（Y 向下），换算与取反在 Python
    });
  }
  for (const ln of lines) {   // E2 已经 getAll 过一次，复用，不再调平台
    if (state(ln, 'getState_Layer') !== LAYER_OUTLINE) continue;
    mech.outline.lines.push({
      x1: state(ln, 'getState_StartX'), y1: state(ln, 'getState_StartY'),
      x2: state(ln, 'getState_EndX'), y2: state(ln, 'getState_EndY'),
      width: state(ln, 'getState_LineWidth'),
    });
  }
  for (const ar of list(await eda.pcb_PrimitiveArc.getAll())) {
    if (state(ar, 'getState_Layer') !== LAYER_OUTLINE) continue;
    mech.outline.arcs.push({
      x1: state(ar, 'getState_StartX'), y1: state(ar, 'getState_StartY'),
      x2: state(ar, 'getState_EndX'), y2: state(ar, 'getState_EndY'),
      angle: state(ar, 'getState_ArcAngle'),
      width: state(ar, 'getState_LineWidth'),
    });
  }

  // 带孔的焊盘：元件焊盘也在 getAll 里，所以要用 pinIds 把两者分开。
  // 孔直径来自 getState_Hole()（形如 ['ROUND', 60]），单位与其它几何一样是 mil。
  for (const p of pads) {
    const hole = state(p, 'getState_Hole');
    if (!hole) continue;
    const pid = state(p, 'getState_PrimitiveId');
    mech.holes.push({
      id: pid,
      from_component: pinIds[pid] === true,
      padNumber: state(p, 'getState_PadNumber'),
      layer: state(p, 'getState_Layer'),
      x: state(p, 'getState_X'),
      y: state(p, 'getState_Y'),
      pad: state(p, 'getState_Pad'),
      hole,
      plated: state(p, 'getState_Metallization') === true,
      padType: state(p, 'getState_PadType'),
      net: state(p, 'getState_Net'),
    });
  }
  out.mech_raw = mech;
  note('outlinePrimitives',
       mech.outline.polylines.length + mech.outline.lines.length + mech.outline.arcs.length);
  note('holePads', mech.holes.length);

  // ---- E5 DFM（只读，采信官方引擎）----
  // 官方文档写明：checkDfm / getDfmRules **仅私有化构建可用**，
  // getDfmAvailability 则「所有构建均可调用」。
  // 所以顺序只能是：先探可用性 -> 可用才跑检查 -> 不可用就记下原因。
  // 绝不在这里补一个「空 issues」冒充「没有违规」—— 那是最危险的一种假数据。
  const dfm = { availability: null, rules: null, check: null, attempts: [] };
  try {
    dfm.availability = await eda.pcb_Dfm.getDfmAvailability();
  } catch (e) {
    dfm.availability = { available: false, reason: 'PROBE_THREW', thrown: String(e).slice(0, 300) };
    dfm.attempts.push({ target: 'getDfmAvailability', ok: false, thrown: String(e).slice(0, 300) });
  }

  const dfmUsable = dfm.availability && dfm.availability.available === true;
  if (dfmUsable) {
    try {
      const rules = await eda.pcb_Dfm.getDfmRules();
      dfm.rules = list(rules).map((r) => ({
        name: r && r.name, comment: r && r.comment,
      }));
      dfm.attempts.push({ target: 'getDfmRules', ok: true, count: dfm.rules.length });
    } catch (e) {
      dfm.attempts.push({ target: 'getDfmRules', ok: false, thrown: String(e).slice(0, 300) });
    }
    // options.rules 省略 = 用默认规则集。传空数组在语义上不等价，
    // 但两种情况都试，把真实返回值记下来而不是猜。
    for (const [label, options] of [['default', undefined], ['empty', { rules: [] }]]) {
      try {
        dfm.check = options === undefined
          ? await eda.pcb_Dfm.checkDfm()
          : await eda.pcb_Dfm.checkDfm(options);
        dfm.attempts.push({ target: 'checkDfm:' + label, ok: true });
        break;
      } catch (e) {
        const msg = String(e).slice(0, 400);
        dfm.attempts.push({
          target: 'checkDfm:' + label, ok: false, thrown: msg,
          // INCOMPLETE_RESULT 与「没有引擎」是两件事：
          // 前者是规则没配全（检查跑了但结果不完整），后者是压根没跑。
          incomplete: /INCOMPLETE_RESULT/i.test(msg),
        });
      }
    }
  } else {
    dfm.attempts.push({ target: 'checkDfm', ok: false, skipped: true,
                        reason: '可用性探测为 false，未执行检查' });
  }
  out.dfm_raw = dfm;
  note('dfmAvailable', dfmUsable);

  // ---- 双路径互校 ----
  // 上面走的是「每类图元 getAll() 一次 + 本地按网分组」。
  // 这里换一条完全不同的路：逐网络 getAllPrimitivesByNet()，且它返回的不是类实例
  // 而是纯数据对象（pcbItemPrimitiveType: 'Track' 带 width 字段），连 getState_ 都不用。
  // 两条路分组方式不同，结果必须一致 —— 不一致就说明其中一条的分组错了。
  // 这会多 N 次调用（N=网络数），所以只在小板上做。
  const VERIFY_MAX_NETS = 50;
  if (names.length && names.length <= VERIFY_MAX_NETS) {
    const mismatch = [];
    let checked = 0;
    for (const n of names) {
      const prims = list(await eda.pcb_Net.getAllPrimitivesByNet(n));
      let minW = null, vias = 0, pads = 0;
      for (const p of prims) {
        if (!p) continue;
        const kind = p.pcbItemPrimitiveType;
        if (kind === 'Track' && p.width != null) {
          if (minW == null || p.width < minW) minW = p.width;
        } else if (kind === 'Via') {
          vias += 1;
        } else if (kind === 'Pad') {
          pads += 1;
        }
      }
      const mine = agg[n] || { pads: 0, vias: 0, min_width: null };
      checked += 1;
      if (pads !== mine.pads) {
        mismatch.push({ net: n, field: 'pins', all: mine.pads, byNet: pads });
      }
      if (vias !== mine.vias) {
        mismatch.push({ net: n, field: 'vias', all: mine.vias, byNet: vias });
      }
      const a = mine.min_width, b = minW;
      // 容差不能是 1e-6：平台内部按 mm 存、按 mil 报，10mil 读出来是
      // 9.9999746（差 2.5e-5 mil），纯浮点噪声。用相对容差 1e-4，
      // 真出错时差的是「几条线宽」，不会漏。
      //
      // 但 1e-4 不够的地方也实测到了：平台只保留 0.1 mil 的精度，
      //   写入 0.080 mm 的走线，
      //   getAll().getState_LineWidth()      -> 3.1496 mil（未量化）
      //   getAllPrimitivesByNet().width      -> 3.1    mil（已量化到 0.1）
      // 差 1.6%，远超 1e-4，被当成「两条路分组不一致」误报。
      // 这不是分组错，是两条接口的表示精度不同，所以先按 0.1 mil 对齐再比。
      // 真错时差的是「几条线宽」（3.1 vs 5.9），对齐后仍然报得出来。
      const q10 = (v) => (v == null ? null : Math.round(v * 10) / 10);
      const aq = q10(a), bq = q10(b);
      const tol = Math.max(1e-6, Math.abs(aq || 0) * 1e-4, Math.abs(bq || 0) * 1e-4);
      const close = (aq == null && bq == null) || (aq != null && bq != null && Math.abs(aq - bq) <= tol);
      if (!close) {
        mismatch.push({ net: n, field: 'min_width', all: a, byNet: b });
      }
    }
    out.verify = { method: 'getAllPrimitivesByNet', nets: checked, ok: mismatch.length === 0, mismatch };
  } else {
    out.verify = { skipped: true, reason: '网络数 ' + names.length + ' 超出互校上限 ' + VERIFY_MAX_NETS };
  }

  // 全部读完才算成功：中途抛错时 ok 必须仍是 false，
  // 否则下游会拿一份「前半段有值、后半段全空」的数据当真。
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
