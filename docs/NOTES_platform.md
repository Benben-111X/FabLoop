# 平台行为陷阱清单（实测记录）

这份文档只记**踩过的坑**，不写 API 说明书。每条都带「怎么发现的」和「怎么躲」。
凡是涉及用户工程文件的，标 ⚠️。

---

## ⚠️ 1. 复制出来的工程副本，保存时会写回原件（最危险）

**现象**：把 `.eprj3` 工程整个复制到别处（改了目录名与清单里的 `name`），
在副本上跑自动布线并 `save()`。副本确实被改写了，**原件也被改写了**，
且原件大小从 289,706 字节变成 310,407 字节，内容里出现了布线数据。
原件的修改时间停在会话关闭那一刻。

**原因**：副本与原件共用**同一个 project uuid**。平台以 uuid 而非路径定位工程，
会话结束时把内存中的工程写回它认为的「home」目录 —— 也就是 `Documents/LCEDA-Pro/projects/<原名>/`。

**代价**：如果没提前做完整备份，用户的工程就被永久改写了。
「我只读，不改你的文件」这句话会变成谎话，而且**没有任何报错**。

**躲法（按优先级）**：

1. **要写操作就用全新工程**：`dmt_Project.createProject('临时名')` 拿一个新 uuid，
   在里面重建设计，不要复制用户工程。
2. **必须复制时，只读不写**：不调用 `save()`、不调用任何 `create/modify/delete`，
   并且**确认会话关闭后比对原件 md5**。
3. **动任何用户工程前，先整目录备份到工作区**，恢复脚本先写好再动手。

**恢复方法**：`shutil.copy2` 备份覆盖回去，再逐个比对 md5。本次恢复后
`PCB1.epcb2` 回到 `f199717815dc0b6eeaee5b8391593352`，与布线前一致。

---

## 2. 无头裸编辑器不能建板

`open --headless true` 起的是没有 workspace 的空编辑器：`createBoard()` 返回
`undefined`、`getBoardInfo()` 报错、`openProject(uuid)` 会挂死（180 s 超时）。

**躲法**：先 `createProject` 落盘，再用 `open --path <那个 .eprj3>` 打开，才有板可建。

## 3. `open --path` 返回 ≠ 工程已加载

命令返回后立刻 `getCurrentProjectInfo()` 得到 `null`，约 8–11 s 后才可用。
期间 `createBoard()` 返回 `null`，且**不报错** —— 很容易写成「板建好了」然后后面全空。

**躲法**：轮询到 `getCurrentProjectInfo()` 非空再继续；不要用固定 `sleep` 一把梭。

## 4. 文档就绪状态在无头下永不 ready

`waitForDocumentReady()` 不会 resolve（`getDocumentReadyState()` 一直是 `notLoaded`）。
`open --path` 能成功，但「等文档就绪」这条路走不通。

**躲法**：打开文档后直接调用图元 API；需要时轮询 `getDocumentReadyState()` 并设上限。

## 5. `getAllPrimitivesByNet()` 返回纯数据对象，不是类实例

同一批图元，`pcb_PrimitiveLine.getAll()` 给的是带 `getState_*` 的类实例；
`pcb_Net.getAllPrimitivesByNet(name)` 给的是纯对象：
`pcbItemPrimitiveType: 'Track' | 'Pad' | 'Via'`、`width`、`startX/endX`，
焊盘是 `topWidth/topHeight`。对后者调 `getState_LineWidth()` 直接 `TypeError`。

**反过来利用它**：这正是天然的「第二条独立路径」，可以用来互校分组是否算错。

## 6. 比较平台浮点数必须带相对容差

10 mil 的线宽读出来是 `9.9999746`（差 2.5e-5）。平台内部按 mm 存、按 mil 报。

**躲法**：容差用相对值（1e-4），别用绝对 1e-6。否则每块板都会报「不一致」，
人就开始忽略这条告警 —— 那比没有互校更糟。

## 7. 空串会伪装成「有值」

- 器件 `material`：铜层 `null`、阻焊层 `""`
- 网络名：板框线、丝印文字的网络是 `""`

空串进报告会渲染成「材料叫空字符串」「一条叫空名字的网络」，看着有值其实没有。

**躲法**：入 JSON 前统一洗成 `null`，并把 `""` 的网络单列到 `unnamed_primitives`。

## 8. `kind` 字段不能当物理判据

叠层里阻焊层是 `kind=other`，却有 0.01 mm 厚度、还带介电常数。
只对 `copper/dielectric` 求和算板厚：少 0.02 mm，而 1.58 vs 1.6 仍在 1% 容差内 ——
**算错且校验放行**。

**躲法**：求和时只按「有没有厚度」筛，不按类型筛；再用总量回头验。

## 9. 自动分配的位号会错

从系统库往空板放器件，平台自动命名：4.7 µH 电感拿到 `U1`，0.005 Ω 采样电阻拿到 `U2`。

**躲法**：位号只作弱证据；分类靠封装 + 库属性 + 文本投票，并输出置信度。

## 10. 器件名是占位符

`getState_Name()` 在真实板上返回 `={Manufacturer Part}`。
型号要从 `supplierId`（C125866）、`props.type`（N沟道）、`props.idRating`（50A）拿。

**躲法**：遇到 `={...}` 形态直接判为占位符，不要当型号参与分类。

---

## 11. 板框只能画折线；多边形源的 Y **不取反**（旧结论已作废）

**现象一**：板框层（`EPCB_LayerId.BOARD_OUTLINE` = **11**）上，用
`pcb_PrimitiveLine.create('', 11, …)` 画四条边，平台直接拒绝：

```
错误：无法创建直线图元，可能是传入的参数不正确。
```

**现象二**：板框只能画成闭合折线 `pcb_PrimitivePolyline.create(net, 11, polygon, width, lock)`，
而 `polygon` 来自 `pcb_MathPolygon.createPolygon(src)`。

**已作废的旧结论**：官方类型说明写着「源数组用 SVG 坐标系（Y 向下），转换时需对 Y 取反」。
此前据此在造板脚本里写时取反、在解析器里读时再取反，两处错误互相抵消，
所有「孔到板边距离」检查看起来都通过。**制造文件证明这是错的**。

**Gerber 实测（唯一未被该信念污染的证据）**：

| 板 | 板框源 / Gerber 板框层 | 焊盘（Gerber 铜层） |
|---|---|---|
| 555 原板 | `R 650,-365,1000,755` → X 16.510~41.910、Y **-28.448~-9.271** mm | Y -24.771~-10.579 mm，同侧 |
| 重建的验证板 | `L` 模式，Y 2000~3574.8 mil | Y 与板框同侧，全部在内 |

源数组里的 `y` 数值与图元/Gerber 的 `y` 数值**一一对应**，不取反。
另外 `R x y w h rot rnd` 的矩形占据 `y ∈ [y−h, y]`（**上边是 y，向下延伸**），
不是直觉上的 `[y, y+h]`。矩形的 4 个角必须显式补回起点，
否则展开成 4 点只有 3 条边，任何矩形板框都会被误报「外形不封闭」。

**躲法**：
1. 板框只走折线，不要试图用直线拼。
2. 写源、读源都不取反；`R` 模式按 `[y−h, y]` 解析并显式闭合。
3. 唯一的判据是**同一包 Gerber 里板框层与铜/钻孔层的坐标包含关系**：
   `python tools/verify_gerber.py --a <A.zip> --b <B.zip>` 会报板框范围、未闭合路径、
   以及有多少铜点和孔落在板框外。它不依赖任何坐标系信念。
4. 抽取时**不要**假设只有一个图元：真实工程可能是一整条折线、也可能带圆弧。

## 12. `deleteBoard` 只删节点，下属 PCB 会变成「孤儿」挂在工程根

**现象**：`dmt_Board.deleteBoard('Board2')` 返回成功，文档树里 Board2 没了，
但它的子项被提升到工程根：`PCB2`、`Schematic2`、`Page P1` 直接出现在顶层，
`itemType` 仍然是 `PCB`。

**后果**：按「遍历工程树，遇到第一个 PCB 就抽」的写法，可能抽到这块**孤儿板** ——
报告里板框、叠层、网络全是空的，而工程本身好好的。这种「空报告」最难归因。

**躲法**：把「挂在 Board 下的 PCB」与「裸 PCB 项」分开收集，
优先用前者；后者只在没有任何 Board 时兜底，并显式告警
（`extract.js` 的 `pcbBoarded` / `pcbOrphan` 计数就是为此）。

## 13. `getAllBoardsInfo()` 在刚 `open --path` 后会连续返回空数组

**现象**：`getCurrentProjectInfo()` 已经返回工程名了，`dmt_Board.getAllBoardsInfo()`
仍然返回 `[]`，**不报错**。同一时刻 `getCurrentProjectInfo().data` 里板子明明在。

**后果**：脚本判「工程里没有板」并抛错，看起来像工程坏了。

**躲法**：找板走文档树（`proj.data` 递归找 `item.pcb.uuid`），
`getAllBoardsInfo()` 只作兜底并轮询。

## 14. `getState_PadType()` 认不出安装孔

焊盘类型的枚举只有三个值：`NORMAL(0) / TEST(1) / MARK_POINT(2)`。
**没有 NPTH / 安装孔这一档** —— 造好的 M3 安装孔读回来是 `padType: 0`。

**躲法**：安装孔靠三个字段一起判：

| 字段 | 安装孔 | 金属化过孔焊盘 |
|---|---|---|
| `getState_Hole()` | `['ROUND', 125.98]` | 非空 |
| `getState_Metallization()` | `false` | `true` |
| `getState_Net()` | `''` | 有网络名 |

三者组合才是判据（见 `model/mech.py: classify_hole`）。
只看「有孔」会把所有金属化焊盘都算成安装孔 —— 这是这类工具最典型的假阳性。

## 15. 焊盘尺寸会被量化到 0.1 mil

写 `['ELLIPSE', 236.2204, 236.2204]`（= 6.0 mm）读回来是 `236.2`，即 **5.9995 mm**。
孔直径不量化（写 125.9843 读回 125.9843）。

**后果**：拿「设计值 6.00」去断言 `== 6.0` 会失败。

**躲法**：真值断言给容差（本项目用 ±0.01 mm），并在报告里按 2 位小数呈现 ——
0.0005 mm 的差对人没有意义，对断言有意义。

## 16. 官方 DFM 在标准构建上**根本不存在** —— 不是配置问题

**现象**（本机 EDA 标准在线构建，实测）：

```text
eda.pcb_Dfm.getDfmAvailability()
  -> { available: false, reason: "NOT_PRIVATE", buildType: "unknown" }   // 不抛错

eda.pcb_Dfm.getDfmRules()
eda.pcb_Dfm.checkDfm()
eda.pcb_Dfm.checkDfm({ rules: [] })
  -> throw "DFM 仅在私有化构建可用"
```

官方类注释原文：

> DFM 仅在**私有化构建**可用，其它构建下无法执行 DFM 检查。

**这意味着什么**：调参、补规则集、重试都没用。换 `options` 的两种写法
（省略 / 空数组）抛的是同一句。想跑官方 DFM，只能换构建。

**躲法**：

1. 先探 `getDfmAvailability()`，`available===true` 才调 `checkDfm()`。
   文档明确「可用性探测所有构建均可调用，且不可用时不抛错」，所以探测本身是安全的。
2. **绝不用 `issues: []` 表示「跑过了没违规」**。不可用时 issues 必然为空，
   下游把它读成「0 条违例 -> 放行」是最坏的一种假数据。本项目用
   `pipeline.DfmUnavailable` 在载入时就截住（CLI 退出码 3）。
3. 区分三种「没有结果」：
   `NO_PROBE_DATA`（没问过，载荷旧） / `NOT_PRIVATE`（问了，说不行） /
   `DFM_NOT_CONFIGURED`（引擎在，规则没配）。三者补法完全不同。

## 17. `checkDfm` 的 `failedItems > 0` 不是「通过」

`getDfmRules()` 里的 `IPCB_DfmCheckResult.failedItems` 只要非零，
按官方说法结果就是 `INCOMPLETE_RESULT`：

> 结果可能不完整：未配置检查规则或存在检查失败项时，将以 `INCOMPLETE_RESULT`
> 错误抛出，不得视为检查通过。

注意是**两种**触发条件：规则没配全、或有检查项失败。后者很容易被忽略 ——
「一堆规则都跑了，就 2 条出错」看起来像「基本通过」，官方定义里不是。

**躲法**：`failedItems` 非零就写进 `_missing`「结果不完整，不得视为通过」，
报告里单独一行 ⚠，不与「0 条风险」并列。

## 18. `IPCB_DfmIssue.position` 是对象，不是数组

实测返回 `{ x: 18.42, y: 26.71 }`；而早期 DEMO 数据里写成 `[18.42, 26.71]`。
两种都能解析，但如果你只按数组写，实机上会得到 `undefined` 而**不报错** ——
报告里那一列静默变空，最难查。

**躲法**：`model/dfm.py: _num()` 同时接受 `dict / list / 单个数`，三路都试。

## 19. `dmt_EditorControl.getCurrentDocumentInfo` 不存在

想确认「当前激活的是不是 PCB 文档」，这个函数名很自然会写出来，但实测
`is not a function`。板文档要用 `dmt_Board.getAllBoardsInfo()` 拿 `pcb.uuid`，
再 `openDocument(uuid)` + 轮询 `getDocumentReadyState()`。

## 20. 独立脚本没有写盘权限，但「生成文件」和「写出文件」是两件事

**现象**：任何 `sys_FileSystem` 的写/查接口都抛同一句：

```
错误：未启用扩展和独立脚本的外部交互权限！
```

受影响的不只是写盘，连 `createDirectoryInFileSystem`、`existsPathInFileSystem`、
`getEdaPath()`、`getDocumentsPath()` 都一起抛错 —— 是整类权限，不是单个方法。

**但它不影响 `getGerberFile()`**：照样返回一个标准 `File`/`Blob`，
`size` 有值、`type` 是 `application/zip`、`arrayBuffer()` 读得出字节。

**于是有一条可复核的替代通道**：

```
eda.pcb_ManufactureData.getGerberFile('名字')   // 平台生成，内存里
  -> await file.arrayBuffer()
  -> Uint8Array -> base64
  -> invoke 的返回值带回
  -> 本地进程 base64 解码后落盘
```

落盘后必须自检三件事，缺一个都可能把坏文件送到下单页：字节数对得上、
首四字节是 `PK\x03\x04`、`zipfile.testzip()` 返回 None（逐成员 CRC）。
`tools/export_gerber.py` 里就是这么做的。

**注意**：Gerber 里带生成时间戳，同一个工程导两次字节不同、sha256 不同。
比对两块板是否「只有一处不同」要看**内容**（孔径定义、D 码），不要看哈希。

## 21. `getDocumentReadyState()` 必须传参，不传恒返回 `notLoaded` 且不报错

**现象**：

```js
await eda.dmt_EditorControl.getDocumentReadyState();
// -> 'notLoaded'   永远是这个值，等多久都一样，不抛错
```

签名是 `getDocumentReadyState(documentUuidOrTabId)`。不传参时它并没有「等待」，
而是回答「没有指定文档」，于是永远是 `notLoaded`。

**后果**：R0 阶段据此得出「无头下文档永不就绪，所以别等」的结论，
`extract.js` 里那段「UI 就绪轮询」实际上一直在空转 —— 它没保证任何事，
只是碰巧后续的 `getAll()` 调用能读到数据，所以一直没暴露。

**正确做法**：接 `openDocument()` 的返回值（tabId），再等：

```js
const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
const ready = await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);  // true/false
```

实测无头下 `waitForDocumentReady` 能正常 resolve（3~15 s），并不会挂死。

---

## 22. 工程目录被客户端占着时，删除会报「这个系统不支持该功能」

清理临时工程时踩到的：四个 `FLE4_MECH_*` 工程，`lceda-pro` 的页签已经关掉、
对工程主文件做独占读也通得过，但删除仍然失败，报的还不是「拒绝访问」：

- 调 `Microsoft.VisualBasic.FileIO.FileSystem.DeleteDirectory($p,'OnlyErrorDialogs','SendToRecycleBin')`
- 抛 `NotSupportedException：这个系统不支持该功能。`

**这句报错是误导。** 同卷 `%TEMP%` 下删同样的内容一次就成功；
把整个工程 `Copy-Item` 到 `%TEMP%` 再删，也一次就成功。
所以既不是路径太长、不是回收站配额、也不是权限不足，
而是**工程目录本身被持有一个 deny-delete 句柄**。

两个判别实验（都不用先删任何东西）：

1. **文件级**：以 `FileShare.None` 打开工程主文件。能打开 ⇒ 文件没被锁——但这说明不了目录。
2. **目录级**：把目录改个名。能改名 ⇒ 没被占用；报 `访问被拒绝` ⇒ 被占用，
   此时回收站接口就会报「这个系统不支持该功能」。

两次实验在同一批目录上都指向后者。
**结论：要清理工程目录，必须先退出 `lceda-pro`；关页签不够，进程还在就不放句柄。**

坑中坑：`[System.IO.File]::Open` 的 mode 参数只认 `Open` / `OpenOrCreate` / `Create` 等枚举名，
传 `'ReadWrite'` 会抛 `MethodException`。用 `catch` 包起来的话，会把这个**参数错误**
误判成「文件被锁」，于是整张表刷成「被锁」而实际一个都没锁。
判别脚本里必须按异常类型分开处理，不能只按「抛没抛」。


---

## 23. 改已有图元不是 `modify()`，是 `toAsync() → setState_*() → done()`

补「原地修复」时才第一次需要**改**东西 —— 之前 E1~E5 全是「建」和「读」。

先按常识去找修改入口，三个方向全落空：

| 找法 | 结果 |
|---|---|
| `eda.pcb_PrimitivePad.modify(...)` | 类上根本没有这个方法 |
| `doc api --class-name PCB_Primitive` | 只有 `findPrimitives` / `getPrimitivesBBox` / `getPrimitiveBoardLine`，没有一个改字 |
| 反射 `Object.getOwnPropertyNames(pad)` | **返回空数组** —— host 对象在 Proxy 后面，`ownKeys` 被挡了 |

正确入口在两处，都不显眼：

1. `doc api --class-name IPCB_PrimitivePad` 列出的那张表里，`getState_*` 下面紧跟着
   一整套 `setState_*`，末尾还有 `toAsync` / `toSync` / `reset` / `done`。
2. `doc api --class-name IPCB_PrimitiveAPI` 里有 `modify(primitiveId, ...args)`、
   `get(id)`、`delete(ids)`、`getAllPrimitiveId()` —— 这些是**接口字段**（`F` 而非 `M`），
   不是类的静态方法，所以按「类的方法」查会漏掉。

实际写法（官方 exampe 里就是这么示范的）：

```js
const a = pad.toAsync();
a.setState_Pad(['ELLIPSE', 23.6, 23.6]);   // 注意单位见第 24 条
await a.done();                             // 不 done 等于没改

const ref = await eda.pcb_PrimitivePad.get(pad.getState_PrimitiveId());
ref.getState_Pad();                         // 从画布重新读，别信手里的旧对象
```

`setState_*` 的返回值仍是图元对象，可以链式；多个字段要在**同一个** `done()` 前设完，
否则中途会短暂出现「新盘径 + 旧孔径」这种不自洽状态。

---

## 24. 尺寸被量化到 0.1 mil，而且量化是四舍五入

探针 `tools/r_probe_units.js`，原始输出存档在 `tests/data/repair_units_record.json`。同一块盘，只改盘径：

| 请求 | 回读 | mil | 差值 |
|---|---|---|---|
| 0.6000 mm | 0.599440 | 23.6 | −0.00056 |
| 0.5500 mm | 0.551180 | 21.7 | +0.00118 |
| 0.5200 mm | 0.520700 | 20.5 | +0.00070 |
| 0.5100 mm | 0.510540 | 20.1 | +0.00054 |
| 0.5588 mm | 0.558800 | 22.0 | 0 |
| 0.5650 mm | 0.563880 | 22.2 | −0.00112 |

六次回读**全部**是 0.1 mil 的整数倍，方向有正有负 —— 是四舍五入，不是向上或向下截断。
常量落在 `model/units.py: STORAGE_GRID_MM`。

**这条对「修到刚好达标」是致命的**：
要孔环 ≥ 0.130 mm，就按 0.130 写外径，平台会存成 5.1 mil = 0.12954 mm ——
**修完仍然不达标**，而且差 0.00046 mm，肉眼看不出、报告也不会报。
所以 `tools/repair.py` 的目标值一律先按网格**向上**取整（`quant_up`），
宁可多一格不可差一点，取整量逐条写进计划表。

同一个网格也解释了另一件事：`extract.js` 的两条互校路径会差 1.6%。
`getAll().getState_LineWidth()` 给未量化的 3.1496 mil，
`getAllPrimitivesByNet().width` 给量化后的 3.1 mil。这不是分组错，
两条接口表示精度不同，互校时先按 0.1 mil 对齐再比（已改，附注释）。

---

## 25. `setState_LineWidth` 吃 mil，不吃 mm；`setState_Hole` 干脆无效

单位不一致，而且是逐个 setter 单独定的，没有统一约定：

| setter | 单位 | 证据 |
|---|---|---|
| `setState_Pad([形状, w, h])` | **mil** | 传 23.622 → 回读 0.5994 mm ✅ |
| `setState_LineWidth(v)` | **mil** | 传 0.1016（当成 mm）→ 回读 0.002581 mm，线宽被削掉 97% ❌ |
| `setState_Diameter(v)`（过孔外径） | **mil** | 传 20.3 → 回读 20.4 mil，同量级 ✅ |
| `setState_Hole(['ROUND', d])` | **无效** | 四种调用方式都试过，见下 |

`setState_Hole` 的四种试法（`tests/data/repair_units_record.json` 的 `holes` 段）：
传 mm 原值、传 mil 值、和 `setState_Pad` 放在同一个 `done()` 里、以及不走 `toAsync`
直接同步 `setState` + `done` —— **全部无效**，孔始终等于盘径。

结论不是「再试试别的写法」，而是**不该改孔**：孔环 =（外径 − 孔径）/ 2，
加大外径就够了，而孔径是机械约束（元件引脚要插得进）。为了迁就工艺档缩孔，
板子做出来插不进去，那是换设计且到货才发现。所以 `r_repair.js` 只改外径，不动孔径。

---

## 26. `createProject()` 之后在同一个会话里造图元，`save()` 返回 true 但一个图元都没落盘

第一次写验证板时踩的，差点把「修复失败」误判成「板子造错了」。

现象：在会话 A（打开着工程 X）里 `createProject()` 建了工程 Y，接着 `createPcb()`、
建板框/焊盘/走线，全部返回了 id，`eda.pcb_Document.save()` 返回 `true`。
但磁盘上 `Y/pcb/PCB1.epcb2` **只有 301 字节**，打开看只有 `DOCHEAD` 和 `META`：

```
{"type":"DOCHEAD"}||{"docType":"PCB",...}|
{"type":"META","ticket":4,"id":"META"}||{"title":"PCB1",...}
```

对比正常一块板（555 板 289 KB、验证板 32 KB），差了三个数量级。

判别（不用猜）：
```bash
ls -l <工程>/pcb/*.epcb2     # 几百字节 = 没落盘；几十 KB = 正常
```

正确顺序是**分两个会话**：
1. 会话 A：`createProject()` → 等 2.5 s → `createPcb()` → `save()`，让 `pcb/` 目录先成形
2. `open --path <新工程>` 起会话 B
3. 会话 B 里再造图元、再 `save()` —— 这时「当前工程」才是那块板

另外 `open` 之后 `getCurrentProjectInfo()` 会短暂返回 `null`。不是失败，是还没加载完；
等 3~4 s 再调即可，别急着报错（第一版探针就把它当成了「没有打开的工程」）。

---

## 27. 同一工程被两个会话同时打开，第二个会话**永远**读不到图元

现象：`pcb_PrimitiveComponent.getAll()` 等接口抛
`TypeError: Cannot read properties of null (reading 'map')`。
一开始以为「文档刚打开要等约 30 s 才就绪」，并在脚本里写了 20 次 × 2 s 的重试 —— 那是
对一次被污染的观察的错误归因（当时恰好有另一个会话开着同一工程）。

对照实验：独占新会话等 12 s、零重试读到 11 个器件；在它存活期间开第二个会话，
3 次调用、累计重试 2 分多钟，**全部 0 个器件、同一个报错**；关掉第二个会话后，
第一个会话立刻又读到 11 个。组件导出曾因此写出只有表头的 CSV 并以 0 退出（静默失败）。

**躲法**：读写工程前先用 `session list` 查占用；有别的存活会话占着同一工程就拒绝，
并告诉用户关掉它（见 `tools/drc.py: holding_sessions()`、`tools/components.py`）。
抽取失败一律不写产物、退出码非 0，不能把「没读到」写成「这块板没有器件」。

---

## 28. `PCB_MathPolygon.discretize()` 文档有、标准构建里没实现

接口索引里能查到，调用返回 `Not implemented`。原本想用它拿到平台自己算出的多边形顶点，
作为「矩形到底在哪」的权威真值；此路不通。最终改用**导出的 Gerber**做判据：
板框层、铜层、钻孔层在同一坐标系里，包含关系一眼可查，也不依赖任何 API 实现。

---

## 29. 新工程落盘后，`.eprj3` 里的 `boards` 仍是空的

用 `createProject()` 建工程、分会话建板、`save()` 后，磁盘上 `pcb/PCB1.epcb2`、`PCB2.epcb2`
都是正常的 150 KB 文件，但 `.eprj3` 里 `boards: []`、`pcb_count: 0` 一直没更新。
`dmt_Board.getAllBoardsInfo()` 在新会话里会**延迟**识别到板（实测需要 15~20 s，
轮询超过 20 次仍可能空），过早调用 `export_gerber.py` 会报「工程里没有板」。

**躲法**：导出前先用探针轮询 `getAllBoardsInfo()`，确认板名都出现再导出；
不要以 `.eprj3` 的 `boards` 字段为准。
