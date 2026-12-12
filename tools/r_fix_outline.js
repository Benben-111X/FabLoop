// 把画**镜像**了的板框翻回正确位置（关于 X 轴：y -> -y）。
//
// 来由：造板脚本曾按 NOTES 第 11 条（已作废）给板框的 Y 取反，板框因此被画在
// 孔/焊盘的镜像一侧 —— Gerber 里板框 Y∈[-H, 0]，铜和孔在 Y∈[0, H]。
// 本脚本是那个错误的逆操作：读出现有板框源，把所有 Y 取反，删旧图画新图。
// 只动板框层（11）上的折线，别的图元一律不碰。
//
// 默认**只出计划**（APPLY=false）：回读板框源、算出新源、原样带回，一个字都不改。
// APPLY=true 才真正删除并重建；SAVE=true 才落盘。由 tools/fix_outline.py 渲染后执行。
//
// 各写法的镜像规则（数值即图元坐标，不涉及任何坐标系翻转，纯几何）：
//   L       x y 成对：y 取反
//   R       x y w h rot round：矩形占 y∈[y-h, y]，镜像后占 [-y, -y+h]，
//           要写成同一语义的 R 就是 y' = h - y。带旋转或圆角的 R 镜像语义未验证，
//           遇到就整条放弃（不做没把握的修改）。
//   ARC     startX startY ARC arcAngle endX endY：起点 Y、终点 Y、圆心角取反（走向反过来）
//   CARC    同 ARC
//   C       三对控制点：每个 y 取反
//   CIRCLE  cx cy r：cy 取反
const APPLY = __APPLY__;
const SAVE = __SAVE__;
const out = { steps: [], plan: [], apply: [] };
const note = (k, v) => out.steps.push({ k, v });
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));
const LAYER = 11;

function mirrorSource(src) {
  const s = src.slice();
  let mode = 'L';
  let i = 0;
  const notes = [];
  const num = (k) => typeof s[k] === 'number';
  const flip = (k) => { s[k] = -s[k]; };
  while (i < s.length) {
    const tok = s[i];
    if (typeof tok === 'string') {
      const m = tok.toUpperCase();
      if (m === 'R') {
        if (i + 6 < s.length && [1, 2, 3, 4, 5, 6].every((k) => num(i + k))) {
          if (s[i + 5] !== 0 || s[i + 6] !== 0) {
            // 旋转/圆角非零的矩形，镜像后锚点怎么对应**没有验证过**。
            // 拿不准就不动：留说明，apply 会因此整条放弃。
            notes.push('R 模式带旋转或圆角，镜像语义未验证，未处理');
            i += 7;
            continue;
          }
          const h = s[i + 3];
          s[i + 2] = h - s[i + 2];        // y' = h - y
          i += 7;
          continue;
        }
        notes.push('R 模式参数不足，未处理');
        i += 1;
        continue;
      }
      if (m === 'CIRCLE') {
        if (i + 2 < s.length && [1, 2].every((k) => num(i + k))) { flip(i + 2); i += 3; continue; }
        notes.push('CIRCLE 参数不足，未处理');
        i += 1;
        continue;
      }
      mode = m;
      i += 1;
      continue;
    }
    if (mode === 'ARC' || mode === 'CARC') {
      // 注意：'ARC' 之后的三个数是「圆心角、终点 X、终点 Y」，起点在 'ARC' 之前
      // （已作为普通点对处理过）。所以取反的是圆心角和终点 Y，**不是**终点 X。
      if (i + 2 < s.length && [0, 1, 2].every((k) => num(i + k))) {
        flip(i); flip(i + 2); i += 3; continue;
      }
      notes.push('圆弧参数不完整，停止');
      break;
    }
    if (mode === 'C') {
      if (i + 5 < s.length && [0, 1, 2, 3, 4, 5].every((k) => num(i + k))) {
        flip(i + 1); flip(i + 3); flip(i + 5); i += 6; continue;
      }
      notes.push('贝塞尔参数不完整，停止');
      break;
    }
    if (i + 1 < s.length && num(i) && num(i + 1)) { flip(i + 1); i += 2; continue; }
    notes.push('无法解析的 token，停止：' + String(tok));
    break;
  }
  return { src: s, notes };
}

try {
  const proj = await eda.dmt_Project.getCurrentProjectInfo();
  if (!proj) throw new Error('当前没有打开的工程，先 open --path <工程>');
  out.project = { name: proj.friendlyName, uuid: proj.uuid };
  const pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo());
  if (!pcbs.length) throw new Error('工程里没有 PCB');
  const tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
  if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);

  const pls = list(await eda.pcb_PrimitivePolyline.getAll())
    .filter((p) => { try { return p.getState_Layer() === LAYER; } catch (e) { return false; } });
  out.outlineCount = pls.length;
  if (!pls.length) throw new Error('板框层（11）上没有折线：没有东西可修');

  for (const p of pls) {
    const id = p.getState_PrimitiveId();
    const g = p.getState_Polygon();
    const src = g && typeof g.getSource === 'function' ? g.getSource() : null;
    if (!Array.isArray(src) || !src.length) {
      out.plan.push({ id, error: '读不到多边形源，跳过（未改动）' });
      continue;
    }
    const m = mirrorSource(src);
    out.plan.push({ id, from: src, to: m.src, notes: m.notes,
                    lineWidth: p.getState_LineWidth(), lock: p.getState_PrimitiveLock() });
  }

  if (!APPLY) {
    note('mode', 'dry-run：只出计划，未做任何修改');
  } else {
    // 先确认每一条都能解析出计划，再统一动手 —— 不做「修一半」的事
    if (out.plan.some((x) => x.error || (x.notes && x.notes.length))) {
      throw new Error('有板框的镜像计划不完整，放弃修改（一条都没动）');
    }
    await eda.pcb_PrimitivePolyline.delete(pls.map((p) => p.getState_PrimitiveId()));
    for (const item of out.plan) {
      const poly = eda.pcb_MathPolygon.createPolygon(item.to);
      if (!poly) throw new Error('新板框源不合法：' + JSON.stringify(item.to));
      const np = await eda.pcb_PrimitivePolyline.create(
        '', LAYER, poly, item.lineWidth, item.lock);
      out.apply.push({ oldId: item.id, newId: np && np.getState_PrimitiveId() });
    }
    const after = list(await eda.pcb_PrimitivePolyline.getAll())
      .filter((p) => { try { return p.getState_Layer() === LAYER; } catch (e) { return false; } });
    out.readback = after.map((p) => p.getState_Polygon().getSource());
    if (SAVE) out.saved = await eda.pcb_Document.save();
    note('mode', 'apply：已删除旧板框并重建' + (SAVE ? '，已保存' : '（未保存）'));
  }
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
