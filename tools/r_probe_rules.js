// 探针 R6：把板厂规则集（JLCPCB Capability）读全。
//
// 起因是一次**打脸**：修完线宽到 4 mil（0.1016 mm），我自己的预检 0 条了，
// 但官方 DRC 仍然报 `copperThickness1oz`。查规则矩阵才发现 Track-Track 要求
// 0.10199878 mm ≈ 4.016 mil —— **我的基准档 0.100 比板厂规则松 0.002**。
// 也就是说「修到刚好过我的线」并不等于「过板厂的线」。
//
// 所以必须把规则集读到数值级别，而不是只读个名字。只读。
const out = { keys: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));

try {
  out.ruleConfigName = await eda.pcb_Drc.getCurrentRuleConfigurationName();
} catch (e) { out.nameError = String(e && e.message || e).slice(0, 200); }

try {
  const all = await eda.pcb_Drc.getAllRuleConfigurations();
  out.allNames = list(all).map((c) => (typeof c === 'string' ? c : (c && (c.name || c.id))));
} catch (e) { out.allError = String(e && e.message || e).slice(0, 200); }

try {
  const cfg = await eda.pcb_Drc.getCurrentRuleConfiguration();
  out.raw = cfg;
  // 结构探查：config 下有哪些大类、每类下有哪些规则
  const c = (cfg && cfg.config) || {};
  out.keys = Object.keys(c);
  out.tree = {};
  for (const k of out.keys) {
    const grp = c[k];
    if (grp && typeof grp === 'object') {
      out.tree[k] = Object.keys(grp);
    }
  }
} catch (e) { out.cfgError = String(e && e.message || e).slice(0, 300); }

return out;
