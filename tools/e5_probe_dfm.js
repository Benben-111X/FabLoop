// E5 探针：只读。探测本构建是否支持官方 DFM，以及三个接口各自的真实行为。
// 结论只有两种，都要原样记下来：
//   1) available=true  -> 可以直接采信 checkDfm 的 issues
//   2) available=false -> 不能伪造 issues，也不能把「没跑成」当成「没问题」
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const err = (e) => {
  const s = String((e && (e.message || e.stack)) || e);
  return s.length > 400 ? s.slice(0, 400) : s;
};

// ---- 0. 先确认当前文档是 PCB（DFM 只对板生效）----
try {
  const info = await eda.dmt_EditorControl.getCurrentDocumentInfo();
  out.doc = { type: info && info.documentType, name: info && info.name };
} catch (e) { out.doc = { error: err(e) }; }

// ---- 1. 可用性 ----
try {
  out.availability = await eda.pcb_Dfm.getDfmAvailability();
  note('getDfmAvailability', 'ok');
} catch (e) {
  out.availability = { thrown: err(e) };
  note('getDfmAvailability', 'throw');
}

// ---- 2. 规则集（只有私有化构建能取）----
try {
  const rules = await eda.pcb_Dfm.getDfmRules();
  out.rules = Array.isArray(rules) ? rules : [];
  out.rules_count = out.rules.length;
  note('getDfmRules', 'ok:' + out.rules_count);
} catch (e) {
  out.rules_error = err(e);
  note('getDfmRules', 'throw');
}

// ---- 3. 实际跑一次检查 ----
// options.rules 传空数组 = 用默认规则集（文档未定义省略行为，两种都试）
const attempts = [];
for (const [label, options] of [['no-arg', undefined], ['empty-rules', { rules: [] }]]) {
  const rec = { label };
  try {
    rec.result = options === undefined
      ? await eda.pcb_Dfm.checkDfm()
      : await eda.pcb_Dfm.checkDfm(options);
    rec.ok = true;
  } catch (e) {
    rec.ok = false;
    rec.thrown = err(e);
    // 官方文档点名会说 INCOMPLETE_RESULT，单独标出来，
    // 因为这和「不支持」是两件事：前者是规则没配全，后者是压根没引擎。
    rec.isIncomplete = /INCOMPLETE_RESULT/i.test(rec.thrown);
  }
  attempts.push(rec);
}
out.attempts = attempts;
return out;
