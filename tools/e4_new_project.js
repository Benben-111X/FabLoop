// 只做一件事：建一个**全新 uuid** 的临时工程，落盘，返回 uuid。
// 硬规矩：凡是要写入的操作，一律建新工程，绝不复制用户工程（见 NOTES_platform 1 号陷阱）。
const out = { steps: [] };
const note = (k, v) => out.steps.push({ k, v });

try {
  const name = 'FLE4_MECH_' + Date.now();
  const uuid = await eda.dmt_Project.createProject(name, name, undefined, undefined, 'E4 结构与固定接口正例板');
  note('createProject', uuid);
  if (!uuid) throw new Error('createProject 返回 undefined');
  out.uuid = uuid;
  out.name = name;

  await new Promise((r) => setTimeout(r, 2000));
  const brief = await eda.dmt_Project.getProjectInfo(uuid);
  out.brief = brief ? { friendlyName: brief.friendlyName, folderUuid: brief.folderUuid,
                        path: brief.path || brief.filePath || brief.localPath || null } : null;
  out.ok = true;
} catch (e) {
  out.error = String((e && e.stack) || e);
}
return out;
