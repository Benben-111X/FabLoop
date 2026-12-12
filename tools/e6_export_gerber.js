// 导出**当前打开那块板**的 Gerber，以 base64 带回，由本地进程落盘。
//
// 为什么不直接写盘：独立脚本没有「外部交互权限」，
// sys_FileSystem.saveFileToFileSystem 一律抛「未启用扩展和独立脚本的外部交互权限」。
// 但 getGerberFile 返回的是标准 File/Blob，读出字节带走是允许的。
// 通道可复核：字节由平台生成，我们只搬运，落盘后由 Python 校验 zip 完整性。
const FILE_TAG = 'FabLoop_AB';

const out = { steps: [] };
const toB64 = (bytes) => {
  const CH = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
  let s = '';
  for (let i = 0; i < bytes.length; i += 3) {
    const a = bytes[i], b = bytes[i + 1], c = bytes[i + 2];
    const n = (a << 16) | ((b || 0) << 8) | (c || 0);
    s += CH[(n >> 18) & 63] + CH[(n >> 12) & 63]
       + (i + 1 < bytes.length ? CH[(n >> 6) & 63] : '=')
       + (i + 2 < bytes.length ? CH[n & 63] : '=');
  }
  return s;
};

// 当前板是谁 —— 报告里要能对上，别导出错了板还不知道
let boardName = null, pcbName = null;
try {
  const cur = await eda.dmt_Board.getCurrentBoardInfo();
  if (cur) { boardName = cur.name; pcbName = cur.pcb && cur.pcb.name; }
} catch (e) { out.steps.push({ k: 'currentBoard-failed', v: String(e).slice(0, 120) }); }

const f = await eda.pcb_ManufactureData.getGerberFile(FILE_TAG + '_' + (pcbName || 'PCB'));
if (!f) return { ok: false, boardName, pcbName, error: 'getGerberFile 返回空（未打开 PCB 文档？）' };

const bytes = new Uint8Array(await f.arrayBuffer());
const sig = Array.from(bytes.slice(0, 4)).map((x) => x.toString(16).padStart(2, '0')).join('');

return {
  ok: sig === '504b0304',
  boardName, pcbName,
  fileName: f.name,
  size: f.size,
  bytesLen: bytes.length,
  sig,
  b64: toB64(bytes),
};
