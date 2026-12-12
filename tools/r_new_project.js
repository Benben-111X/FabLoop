// 一次建 N 个**全新 uuid** 的空工程，落盘，返回名字。
//
// 硬规矩不变：凡是要写入的操作，一律建新工程，绝不碰用户工程
// （NOTES_platform 1 号陷阱：复制出来的工程副本保存时会写回原件）。
//
// 为什么要一次建多个：每个新工程都必须在 `open --path <新工程>` 起的
// **新会话**里造图元（NOTES 第 26 条），所以流程是「建工程 → 关会话 →
// 逐个 open」。建工程这一步本身和当前打开的是哪个工程无关，
// 放在一个不重要的会话里做最干净。
//
// 前缀由 PREFIX 给出，后面接毫秒时间戳，保证不与任何现有工程重名。
const out = { projects: [], steps: [] };
const note = (k, v) => out.steps.push({ k, v });
const PREFIX = 'FLR_FRAME_';

let n = 0;
for (let i = 0; i < 20; i++) {
  try {
    const s = await eda.dmt_Board.getAllBoardsInfo();
    if (Array.isArray(s) && s.length) break;
  } catch (e) { /* 还没就绪，接着等 */ }
  await new Promise((r) => setTimeout(r, 500));
}
note('ctx', 'ready');

for (let i = 0; i < 3; i++) {
  try {
    const name = PREFIX + Date.now() + '_' + i;
    const uuid = await eda.dmt_Project.createProject(
      name, name, undefined, undefined, 'FabLoop 坐标系修正后的验证工程');
    if (!uuid) throw new Error('createProject 返回 undefined');
    await new Promise((r) => setTimeout(r, 1500));
    out.projects.push({ name, uuid, index: i });
  } catch (e) {
    out.steps.push({ k: 'error_' + i, v: String((e && e.stack) || e).slice(0, 300) });
  }
}
out.ok = out.projects.length === 3;
return out;
