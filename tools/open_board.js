// 打开指定板（按名字），供「工程里有 A/B 两块板」时选板抽取。
// 用法：把 TARGET 改成板名后 invoke。名字取 dmt_Board.getAllBoardsInfo() 的 name。
const TARGET = 'A_ASIS';

const out = { target: TARGET, steps: [] };
const list = (x) => (Array.isArray(x) ? x : (x ? [x] : []));

let boards = [];
for (let i = 0; i < 40; i++) {
  boards = await eda.dmt_Board.getAllBoardsInfo() || [];
  if (boards.length) break;
  await new Promise((r) => setTimeout(r, 500));
}
out.available = list(boards).map((b) => b && b.name);

const b = list(boards).find((x) => x && x.name === TARGET);
if (!b || !b.pcb || !b.pcb.uuid) {
  out.ok = false;
  out.error = '没有名为 ' + TARGET + ' 的板；可选：' + out.available.join(', ');
  return out;
}
const tabId = await eda.dmt_EditorControl.openDocument(b.pcb.uuid);
out.tabId = tabId;
out.ready = await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
out.pcb = b.pcb.name;
out.ok = out.ready === true;
return out;
