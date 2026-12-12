// DRC 抽取（只读）。由 `lceda-pro invoke --code-file` 当函数体执行，所以能顶层 return。
//
// 与 r_probe_drc.js 的区别：那边是探路，这边是产品路径 —— 只取
// `model/drc.py` 需要的字段，且**必须**把「没查到」和「查到 0 条」分开表达。
//
// 顺序不能反（实测）：
//   先 `getDrcResult()` 读到的多半是 `{state:'notChecked', totalCount:0}` ——
//   那是「没跑过」，把它读成「0 条违例」就会给出一个假的绿色结论。
//   所以这里先跑 `checkDetailed()`，再把「跑前的 result」和「跑后的 result」
//   各记一份，让下游能看见这两者本来是不同的东西。
//
// 不 create / modify / delete，不 save。DRC 检查本身不写工程文件（实测前后 md5 一致）。
const out = {};
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const err = (e) => String((e && (e.message || e.stack)) || e).slice(0, 500);

// ---- 1. 打开工程里的 PCB ----
let opened = false;
try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程：先用 open --path <*.eprj3> 打开');
  out.project = { name: proj.friendlyName, uuid: proj.uuid };

  const found = [];
  const walk = (items) => {
    for (const it of (items || [])) {
      if (!it) continue;
      if (it.pcb && it.pcb.uuid) found.push({ uuid: it.pcb.uuid, name: it.pcb.name });
      // 游离 PCB（删板残留）：itemType 大小写各版本不一，两个都认
      const t = String(it.itemType || '').toUpperCase();
      if (t === 'PCB' && it.uuid) found.push({ uuid: it.uuid, name: it.name });
      if (Array.isArray(it.data)) walk(it.data);
      if (Array.isArray(it.page)) walk(it.page);
    }
  };
  walk(proj.data);
  if (!found.length) {
    for (const p of list(await eda.dmt_Pcb.getAllPcbsInfo())) {
      found.push({ uuid: p.uuid, name: p.name });
    }
  }
  if (!found.length) throw new Error('工程里没有 PCB 文档');
  const tabId = await eda.dmt_EditorControl.openDocument(found[0].uuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  out.pcb = { uuid: found[0].uuid, name: found[0].name };
  opened = true;
} catch (e) {
  out.drcError = err(e);
}

// ---- 2. 规则集名（板厂能力的来源）----
// `JLCPCB Capability(Two Layers Board)` 这种名字本身就是证据：
// 判定用的是板厂能力规则集，不是我编的阈值。
try {
  out.ruleConfigName = await eda.pcb_Drc.getCurrentRuleConfigurationName();
} catch (e) { out.ruleConfigNameError = err(e); }

// ---- 3. 跑前的 result（用来证明「没跑过 = 0 条」这个陷阱）----
try {
  const r = await eda.pcb_Drc.getDrcResult();
  out.resultBefore = r ? { state: r.state, totalCount: r.totalCount, failedItems: r.failedItems } : null;
} catch (e) { out.resultBeforeError = err(e); }

// ---- 4. 真跑 ----
if (opened) {
  try {
    const t0 = Date.now();
    const det = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
    out.durationMs = Date.now() - t0;
    out.detailed = {
      state: det && det.state,
      totalCount: det && det.totalCount,
      failedItems: det && det.failedItems,
      checkedAt: det && det.checkedAt,
      groups: list(det && det.groups),
      // 全量明细，不截断：下游要按成因分类，截了就没法分类
      violations: list(det && det.violations).map((v) => ({
        ruleName: v && v.ruleName,
        errorType: v && v.errorType,
        position: v && v.position,
        obj1: v && v.obj1,
        obj2: v && v.obj2,
        layerIds: v && v.layerIds,
        explanation: v && v.explanation,
        minDistance: v && v.minDistance,
        clearance: v && v.clearance,
        globalIndex: v && v.globalIndex,
      })),
    };
  } catch (e) {
    // INCOMPLETE_RESULT 走这里。这不是"没违例"，是"没查全"，必须原样往上报。
    out.detailed = {
      state: 'incomplete',
      probeError: err(e),
      failedItems: null,
      totalCount: null,
      violations: [],
    };
  }
} else {
  out.detailed = { state: 'notChecked', probeError: '未打开 PCB，未执行检查', violations: [] };
}

// ---- 5. 跑后的 result（官方会把结果缓存进文档状态）----
try {
  const r = await eda.pcb_Drc.getDrcResult();
  out.resultAfter = r ? { state: r.state, totalCount: r.totalCount, failedItems: r.failedItems } : null;
} catch (e) { out.resultAfterError = err(e); }

return out;
