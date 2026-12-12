// 规则集抽取（只读）。由 `lceda-pro invoke --code-file` 当函数体执行。
//
// 取的是「这块板当前生效的板厂规则集」—— 实测 `JLCPCB Capability(Two Layers Board)`，
// 也就是 DRC 判定用的那一套。修复的目标值必须以它为准，不能以我自己的基准档为准
// （见 model/rules.py 开头那段被打脸的记录）。
//
// 只读：不 create / modify / delete，不 save，也不改规则配置。
const out = {};
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const err = (e) => String((e && (e.message || e.stack)) || e).slice(0, 400);

try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  out.project = proj ? { name: proj.friendlyName, uuid: proj.uuid } : null;
} catch (e) { out.projectError = err(e); }

// 规则配置是按工程存的，但不要求先打开 PCB 文档（实测读得到）；
// 若某版本要求有文档，调用方可以先用 drc.py 打开。
try {
  out.ruleConfigName = await eda.pcb_Drc.getCurrentRuleConfigurationName();
} catch (e) { out.ruleConfigNameError = err(e); }

try {
  const all = await eda.pcb_Drc.getAllRuleConfigurations();
  out.allRuleConfigNames = list(all).map((c) =>
    (typeof c === 'string' ? c : (c && (c.name || c.id))));
} catch (e) { out.allRuleConfigNamesError = err(e); }

try {
  const cfg = await eda.pcb_Drc.getCurrentRuleConfiguration();
  // 原样带走：解析放在 Python（必须能单测），JS 侧不做任何解释
  out.raw = cfg;
  const c = (cfg && cfg.config) || {};
  // 顺带记一份「哪些规则是空数组」—— 空数组 = 这套能力表没配这条，
  // 报告里必须说「没人看这条」，否则「没报」会被读成「没问题」。
  out.emptyRules = [];
  for (const grp of Object.keys(c)) {
    const g = c[grp];
    if (!g || typeof g !== 'object' || Array.isArray(g)) continue;
    for (const k of Object.keys(g)) {
      if (Array.isArray(g[k]) && g[k].length === 0) out.emptyRules.push(grp + ' / ' + k);
    }
  }
  out.groups = Object.keys(c);
} catch (e) { out.rawError = err(e); }

return out;
