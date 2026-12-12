// 原地修复执行器：把「该改哪条、改成多少」变成 PCB 上真实的修改。
//
// 用法（Python 侧 tools/repair.py 会组装 args）：
//   lceda-pro invoke --session <id> --code-file tools/r_repair.js --args '{"actions":[...]}'
//
// args 形状：
//   {
//     "dry_run": false,
//     "actions": [
//       {"key":"N12",  "kind":"pad_size",    "net":"N12",  "from_mm":0.508, "to_mm":0.5156},
//       {"key":"PH_U", "kind":"trace_width", "net":"PH_U", "from_mm":1.016, "to_mm":1.10}
//     ]
//   }
//
// ── 三条实测结论，全部来自本仓库的探针，不是文档抄的 ──────────────────
//
// 1. **改法不是 modify()，是 `toAsync() → setState_*() → done()`**
//    改完必须 `done()` 才落到画布；`setState_*` 的返回值仍是图元，可以用链式。
//    同步模式下（不 toAsync）直接 setState 也会生效，但多个字段要一次 done()
//    才原子，所以统一走异步。
//
// 2. **尺寸被量化到 0.1 mil，且是四舍五入**（探针三轮实测，见 out/r_probe/）
//    请求 0.6000 mm → 存成 23.6 mil = 0.59944 mm
//    请求 0.5500 mm → 存成 21.7 mil = 0.55118 mm
//    请求 0.5588 mm → 存成 22.0 mil = 0.55880 mm（整数 mil 不偏）
//    这条对「修到刚好达标」是致命的：0.130 mm = 5.1181 mil 四舍五入成 5.1 mil
//    = 0.12954 mm，**仍然不达标**。所以 to_mm 一律先向上取整到 0.1 mil 网格，
//    再写进去；下面的 quantUp() 就是干这个的，且会在结果里回报取整量。
//
// 3. **孔径改不了，也不该改**
//    `setState_Hole` 实测四种调用方式（mm 值 / mil 值 / 同一 done 里连改 / 同步模式）
//    全部无效，孔会被写成「跟盘径一样大」。但这不影响修复：环宽 = (盘径 − 孔径)/2，
//    加大盘径就够了，而且孔径是机械约束（元件引脚要插得进），本来就不该为了
//    迁就工艺档去缩小它。因此本执行器**只改盘径，不动孔径**。
const out = { actions: [], summary: {}, warnings: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));

// 图元集合的取法必须各自兜住。
// 实测：某些板子上 `pcb_PrimitivePad.getAll()` 会在 API 内部对 null 做 map 而抛
// `TypeError: Cannot read properties of null (reading 'map')` —— 错在平台侧，
// 但后果是整次修复一条都没改，而日志里只有一行看不懂的 TypeError。
// 这里逐个取、逐个记账：拿不到的那一类只是「这次修不了它」，不该拖垮其它类。
const safeGet = async (getter, name) => {
  try {
    const v = await getter();
    return list(v);
  } catch (e) {
    out.warnings.push(`${name}.getAll() 抛错，按空集处理：` + String(e && e.message || e).slice(0, 120));
    return [];
  }
};

const MM = 1 / 0.0254;                       // 1 mm = 39.3700787 mil
const toMm = (v) => +(v * 0.0254).toFixed(6);
const toMil = (v) => +(v * MM).toFixed(6);

// 向上对齐到 0.1 mil 网格。减 1e-9 是为了让「本身就在网格上」的值不被抬高一格。
const quantUpMm = (mmv) => Math.ceil(mmv * MM * 10 - 1e-9) / 10 * 0.0254;

const near = (a, b, tol = 0.003) => Math.abs(a - b) <= tol;

try {
  const A = (typeof __CLI__ !== 'undefined' && __CLI__ && __CLI__.args) || {};
  const actions = list(A.actions);
  const dryRun = !!A.dry_run;
  out.dry_run = dryRun;
  if (!actions.length) throw new Error('args.actions 为空，没有要改的东西');

  // 拍一张动工前的快照：任何一条改动都能凭它回滚，也让报告能写「改前是多少」
  const pads = await safeGet(() => eda.pcb_PrimitivePad.getAll(), 'PrimitivePad');
  const polys = await safeGet(() => eda.pcb_PrimitivePolyline.getAll(), 'PrimitivePolyline');
  const lines = await safeGet(() => eda.pcb_PrimitiveLine.getAll(), 'PrimitiveLine');
  const vias = await safeGet(() => eda.pcb_PrimitiveVia.getAll(), 'PrimitiveVia');
  out.snapshot = { pads: pads.length, polylines: polys.length, lines: lines.length, vias: vias.length };

  const padShapeMm = (p) => {
    const s = p.getState_Pad();
    // ['ELLIPSE', w, h] / ['RECT', w, h] / ['OVAL', w, h]，只认前三元组
    return { kind: s[0], w: toMm(s[1]), h: toMm(s[2]) };
  };

  for (const act of actions) {
    const rec = {
      key: act.key || act.net || '?',
      kind: act.kind,
      net: act.net,
      from_mm: act.from_mm,
      to_mm_requested: act.to_mm,
      matched: 0,
      changed: [],
      errors: [],
    };
    try {
      if (act.kind === 'via_resize') {
        // 孔与外径一起改，**同一次 done**。
        //
        // 为什么合并：孔环 = (外径 − 孔径) / 2。分两条动作改，中间会出现
        // 「孔变大了、外径还没跟上」的瞬间，孔环先变负；而且第二条按「当前尺寸」
        // 匹配会因为第一条已经改了尺寸而失配，修到一半就停下。
        //
        // 为什么现在敢碰孔径了：这一点推翻了我先前的结论。Pad 的
        // `setState_Hole(['ROUND', v])` 确实四种写法全无效，但 Via 有专用 setter
        // `setState_HoleDiameter`，实测把 10 mil 改到 11.8 mil 生效、可回读、可落盘。
        // 所以规则要改成「**元件焊盘孔不动**（那是引脚机械约束），过孔孔可以往上改」。
        //
        // 但值照样被量化到 0.1 mil：请求 0.300 mm（11.811 mil）存成 11.8 mil
        // = 0.29972 mm，**仍低于板厂 viaInnerdiameterMin 0.300**。所以目标必须向上取整。
        const targetHole = quantUpMm(act.to_hole_mm);
        const targetDia = quantUpMm(act.to_dia_mm);
        rec.to_hole_mm_quantized = +targetHole.toFixed(6);
        rec.to_dia_mm_quantized = +targetDia.toFixed(6);
        rec.quant_delta_mm = +(targetHole - act.to_hole_mm).toFixed(6);

        const hits = vias.filter((v) => {
          if (act.net && v.getState_Net() !== act.net) return false;
          const hole = toMm(v.getState_HoleDiameter());
          // 有 from_hole_mm 就按它筛，避免把已经合格的孔一起放大
          if (act.from_hole_mm != null && !near(hole, act.from_hole_mm)) return false;
          return true;
        });
        rec.matched = hits.length;
        if (!hits.length) {
          rec.errors.push(`没有孔径≈${act.from_hole_mm} mm 且网络=${act.net} 的过孔`);
        }

        for (const v of hits) {
          const id = v.getState_PrimitiveId();
          const b = { hole_mm: toMm(v.getState_HoleDiameter()),
                      dia_mm: toMm(v.getState_Diameter()) };
          b.ring_mm = +(((b.dia_mm - b.hole_mm) / 2).toFixed(6));
          const locked = (() => { try { return !!v.getState_PrimitiveLock(); } catch (e) { return false; } })();
          if (locked) { rec.errors.push(`${id} 已锁定，跳过`); continue; }
          if (dryRun) {
            rec.changed.push({ id, before_mm: b, dry_run: true,
                               after_hole_mm: rec.to_hole_mm_quantized,
                               after_dia_mm: rec.to_dia_mm_quantized });
            continue;
          }
          const a = v.toAsync();
          a.setState_HoleDiameter(targetHole * MM);
          a.setState_Diameter(targetDia * MM);
          await a.done();

          const ref = await eda.pcb_PrimitiveVia.get(id);
          const af = { hole_mm: toMm(ref.getState_HoleDiameter()),
                       dia_mm: toMm(ref.getState_Diameter()) };
          af.ring_mm = +(((af.dia_mm - af.hole_mm) / 2).toFixed(6));
          rec.changed.push({
            id, before_mm: b, after_mm: af,
            // 分开报：环够不够（修复成不成）／孔够不够板厂下限（做不做得出来）
            meets_required: act.required_ring_mm == null ? null
              : af.ring_mm >= act.required_ring_mm - 1e-9,
            hole_meets_required: act.required_hole_mm == null ? null
              : af.hole_mm >= act.required_hole_mm - 1e-9,
            readback_ok: near(af.hole_mm, rec.to_hole_mm_quantized, 0.0005)
              && near(af.dia_mm, rec.to_dia_mm_quantized, 0.0005),
          });
        }
      } else if (act.kind === 'pad_size') {
        // 目标值向上对齐到实际存储网格，避免「修完还差一点点」
        const target = quantUpMm(act.to_mm);
        rec.to_mm_quantized = +target.toFixed(6);
        rec.quant_delta_mm = +(target - act.to_mm).toFixed(6);

        const hits = pads.filter((p) => {
          const netOk = !act.net || p.getState_Net() === act.net;
          if (!netOk) return false;
          const s = padShapeMm(p);
          return near(s.w, act.from_mm) || near(s.h, act.from_mm);
        });
        rec.matched = hits.length;
        if (!hits.length) {
          rec.errors.push(`没有盘径≈${act.from_mm} mm 且网络=${act.net} 的焊盘`);
        }

        for (const p of hits) {
          const id = p.getState_PrimitiveId();
          const before = padShapeMm(p);
          const locked = (() => { try { return !!p.getState_PrimitiveLock(); } catch (e) { return false; } })();
          if (locked) { rec.errors.push(`${id} 已锁定，跳过`); continue; }
          if (dryRun) {
            rec.changed.push({ id, before_mm: before, after_mm: { ...before, w: rec.to_mm_quantized, h: rec.to_mm_quantized }, dry_run: true });
            continue;
          }
          // 同一 done() 里把 w/h 一起递交，避免中间态出现 0.1 mil 的错配
          const a = p.toAsync();
          a.setState_Pad([before.kind, target, target]);
          await a.done();

          const ref = await eda.pcb_PrimitivePad.get(id);
          const after = padShapeMm(ref);
          rec.changed.push({
            id,
            before_mm: before,
            after_mm: after,
            readback_ok: near(after.w, rec.to_mm_quantized, 0.0005),
          });
        }
      } else if (act.kind === 'trace_width') {
        const target = quantUpMm(act.to_mm);
        rec.to_mm_quantized = +target.toFixed(6);
        rec.quant_delta_mm = +(target - act.to_mm).toFixed(6);

        // 走线可能落在 polyline（多边形铺线）或 line（普通线段）里，两种都要扫，
        // 否则「同一个网络改了 3 条、漏了 5 条」这种半修状态会被当成成功。
        const targets = [];
        for (const o of polys) {
          if (act.net && o.getState_Net() !== act.net) continue;
          if (near(toMm(o.getState_LineWidth()), act.from_mm)) targets.push({ obj: o, kind: 'polyline' });
        }
        for (const o of lines) {
          if (act.net && o.getState_Net() !== act.net) continue;
          if (near(toMm(o.getState_LineWidth()), act.from_mm)) targets.push({ obj: o, kind: 'line' });
        }
        rec.matched = targets.length;
        if (!targets.length) rec.errors.push(`没有线宽≈${act.from_mm} mm 且网络=${act.net} 的走线`);

        for (const t of targets) {
          const id = t.obj.getState_PrimitiveId();
          const before = toMm(t.obj.getState_LineWidth());
          if (dryRun) {
            rec.changed.push({ id, kind: t.kind, before_mm: before, after_mm: rec.to_mm_quantized, dry_run: true });
            continue;
          }
          const a = t.obj.toAsync();
          // `setState_LineWidth` 吃 **mil**，不是 mm。
          // 实测：传 0.1016（当成 mm 的 0.1016）进去，回读是 0.002581 mm —— 正好
          // 是 0.1016 mil 换算成 mm 的值，线宽被削掉了 97%。这一条足以把板子做废。
          a.setState_LineWidth(target * MM);
          await a.done();
          const cls = t.kind === 'polyline' ? eda.pcb_PrimitivePolyline : eda.pcb_PrimitiveLine;
          const ref = await cls.get(id);
          const after = toMm(ref.getState_LineWidth());
          rec.changed.push({ id, kind: t.kind, before_mm: before, after_mm: after,
                             meets_required: act.required_mm == null ? null : after >= act.required_mm - 1e-9,
                             readback_ok: near(after, rec.to_mm_quantized, 0.0005) });
        }
      } else if (act.kind === 'via_diameter') {
        // 孔环在过孔上：(外径 − 孔径) / 2。修法是**只加外径，不动孔径** ——
        // 孔径是机械约束（元件引脚/过孔用途），改小了是换设计不是修工艺。
        const target = quantUpMm(act.to_mm);
        rec.to_mm_quantized = +target.toFixed(6);
        rec.quant_delta_mm = +(target - act.to_mm).toFixed(6);
        const targetMil = target * MM;

        const hits = vias.filter((v) => {
          if (act.net && v.getState_Net() !== act.net) return false;
          return near(toMm(v.getState_Diameter()), act.from_mm);
        });
        rec.matched = hits.length;
        if (!hits.length) rec.errors.push(`没有外径≈${act.from_mm} mm 且网络=${act.net} 的过孔`);

        for (const v of hits) {
          const id = v.getState_PrimitiveId();
          const before = { dia_mm: toMm(v.getState_Diameter()),
                           hole_mm: toMm(v.getState_HoleDiameter()) };
          before.ring_mm = +(((before.dia_mm - before.hole_mm) / 2).toFixed(6));
          const locked = (() => { try { return !!v.getState_PrimitiveLock(); } catch (e) { return false; } })();
          if (locked) { rec.errors.push(`${id} 已锁定，跳过`); continue; }
          if (dryRun) {
            rec.changed.push({ id, before_mm: before, dry_run: true,
                               after_dia_mm: rec.to_mm_quantized });
            continue;
          }
          const a = v.toAsync();
          a.setState_Diameter(targetMil);
          await a.done();
          const ref = await eda.pcb_PrimitiveVia.get(id);
          const after = { dia_mm: toMm(ref.getState_Diameter()),
                          hole_mm: toMm(ref.getState_HoleDiameter()) };
          after.ring_mm = +(((after.dia_mm - after.hole_mm) / 2).toFixed(6));
          rec.changed.push({
            id, before_mm: before, after_mm: after,
            // 两个判据要分开看：
            //   meets_required —— 修完之后**够不够用**（这是修复成不成）
            //   readback_ok    —— 存进去的是不是我要的那个数（这是平台行为是否可预测）
            // 实测两者会不一致：请求 0.51562 mm，平台存成 20.4 mil = 0.51816 mm，
            // 比请求大 1 格。修复目标达成了，但「写多少得多少」这个假设不成立。
            // 把两者都报出来，不拿前者的成功去掩盖后者的失败。
            meets_required: act.required_mm == null ? null : after.ring_mm >= act.required_mm - 1e-9,
            readback_ok: near(after.dia_mm, rec.to_mm_quantized, 0.0005),
          });
        }
      } else {
        rec.errors.push('未知 kind：' + String(act.kind));
      }
    } catch (e) {
      rec.errors.push(String((e && e.message) || e).slice(0, 200));
    }
    out.actions.push(rec);
  }

  out.summary = {
    actions: out.actions.length,
    objects_changed: out.actions.reduce((n, r) => n + (r.changed || []).length, 0),
    with_errors: out.actions.filter((r) => (r.errors || []).length).length,
    readback_mismatch: out.actions.reduce(
      (n, r) => n + (r.changed || []).filter((c) => c.readback_ok === false).length, 0),
  };

  if (!dryRun && out.summary.objects_changed) {
    out.saved = await eda.pcb_Document.save();
  }
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
