// 探测：无头会话里能否真的把 Gerber 写到磁盘。
// 只读工程（导出不改设计），但会往 out/order 落文件。
const out = { steps: [], probes: {} };

// 执行前由调用方注入绝对路径（EDA 内 cwd 不保证）；未注入时退回相对路径仅作兜底。
const OUT_DIR = (typeof globalThis !== 'undefined' && globalThis.FABLOOP_OUT_DIR) || 'out/order';
const note = (k, v) => { out.steps.push({ k, v }); };

try {
  out.probes.hasManufactureData = !!(eda.pcb_ManufactureData);
  out.probes.hasGetGerberFile = !!(eda.pcb_ManufactureData && eda.pcb_ManufactureData.getGerberFile);
  out.probes.hasSaveToFs = !!(eda.sys_FileSystem && eda.sys_FileSystem.saveFileToFileSystem);
} catch (e) {
  out.steps.push({ k: 'module-probe-failed', v: String(e).slice(0, 200) });
}

// 目录先用平台接口建（客户端对外部路径有白名单，先试它自己的创建接口）
try {
  out.probes.mkdir = await eda.sys_FileSystem.createDirectoryInFileSystem(OUT_DIR);
} catch (e) { out.steps.push({ k: 'mkdir-failed', v: String(e).slice(0, 160) }); }
try {
  out.probes.dirExists = await eda.sys_FileSystem.existsPathInFileSystem(OUT_DIR);
} catch (e) { out.steps.push({ k: 'exists-failed', v: String(e).slice(0, 160) }); }

// 平台自己的文档目录在哪（用来判断白名单范围）
for (const fn of ['getEdaPath', 'getDocumentsPath', 'getProjectsPaths']) {
  try { out.probes[fn] = await eda.sys_FileSystem[fn](); }
  catch (e) { out.probes[fn] = 'ERR ' + String(e).slice(0, 120); }
}

// 取 Gerber：返回 File 对象，先看它的形状再决定怎么写盘
let f = null;
try {
  f = await eda.pcb_ManufactureData.getGerberFile('FabLoop_A_Gerber');
} catch (e) {
  out.steps.push({ k: 'getGerberFile-threw', v: String(e).slice(0, 400) });
}
if (f) {
  out.probes.file = {
    keys: Object.keys(f),
    name: f.name, size: f.size, type: f.type,
    ctor: f.constructor && f.constructor.name,
    isBlob: (typeof Blob !== 'undefined') && (f instanceof Blob),
  };
  // 试着直接写盘（fileName 参数给完整名，uri 给目录）
  try {
    out.probes.saved = await eda.sys_FileSystem.saveFileToFileSystem(OUT_DIR, f, 'A_test.zip');
  } catch (e) {
    out.steps.push({ k: 'save-threw', v: String(e).slice(0, 400) });
  }
} else {
  out.steps.push({ k: 'gerber-null', v: 'getGerberFile 返回空（未打开 PCB 文档时常见）' });
}

return out;
