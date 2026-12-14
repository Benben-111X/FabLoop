# FabLoop · 制造闭环 Agent

[![DFM](https://github.com/Benben-111X/FabLoop/actions/workflows/dfm.yml/badge.svg)](https://github.com/Benben-111X/FabLoop/actions/workflows/dfm.yml)

> **参赛信息**：嘉立创 EDA「AI 驱动硬件开发 — 工具生态热身赛」· **AI Agent 赛道**
> · 统一话题 **#嘉立创EDA AI生态热身赛**
> · 提交材料与自查清单见 [docs/SUBMISSION.md](docs/SUBMISSION.md)

> 采信嘉立创 EDA 官方 DFM 判定，把每一条违规同时交给两条出路——
> **改版图**（花工时）与**升工艺档**（花钱），用一张覆盖矩阵和成本目标函数求出
> 总代价最低的组合，原地写回可编辑工程，再跑 DRC/DFM 二次复核，交付量化对照报告。

立项名称：工程检测助手　·　赛道：AI Agent　·　赛事：嘉立创 EDA「AI 驱动硬件开发工具生态热身赛」

> **只想先跑起来？** 直接跳 [七、快速开始](#七快速开始5-分钟不需要板子)——5 分钟、不需要板子、不需要开 EDA 客户端。
> **想验证它没在骗人？** 看 [docs/VERIFY.md](docs/VERIFY.md)：三处「故意改坏输入」的测试，以及各自的预期反应。

<img src="docs/architecture.svg" alt="FabLoop 处理流程：只读抽取 → 采信官方 DFM 判定 → 双账本求解 → 择优三态解 → 写回并二次复核 → 四份交付物" width="760">

## 30 秒速览

| 你可能想问 | 一句话回答 | 证据在哪 |
|---|---|---|
| 这东西到底做什么 | 把「板子能不能过」换算成一道成本题：**改版图**还是**加钱升工艺档** | [1.3 实测对照](#13-实测推荐解同时打败两条直觉路线) |
| 我凭什么信它 | 三处「故意改坏输入」，它每次都报警；改坏基准、改坏下单包也一样 | [docs/VERIFY.md](docs/VERIFY.md) |
| 有没有在吹牛 | 平台已有的能力全部标注「官方」，创新点只有双账本与闭环 | [第零节](#零先读这一节我们不重写检测) |
| 验收表填了几分 | 10 条里 6 条现在就能当场复算，2 条**验证手段不存在**，2 条**该做没做**——逐条写了证据与补法 | [docs/PLAN.md](docs/PLAN.md#验收状态2026-12-14-核对) |
| 怎么最快看到结果 | 双击 `verify.cmd`，13 项自动检查，看完 `ALL PASSED` 即可 | [第七节](#七快速开始5-分钟不需要板子) |
| AI 到底在哪 | 模型只做两件事：把中文需求翻成工具调用、把结果讲成人话；**判定与金额一行都不经过它** | [第八节](#八ai-agent-层模型做什么不做什么) |
| 怎么复现模型那段 | 无 Key：`python -m agent.cli demo`；有 Key：`run --record` 再 `replay` | [docs/MODEL_INTEGRATION.md](docs/MODEL_INTEGRATION.md) |
| 它不能做什么 | 不自动重布线、不重写 DFM 规则、不做外壳干涉、本轮不打板实测 | [第二节](#二能力边界主动划死不做的事明确写出来) |

## 目录

- [零、先读这一节：我们不重写检测](#零先读这一节我们不重写检测)
- [一、核心创新：双账本 + 集合覆盖](#一核心创新双账本--集合覆盖)
- [二、能力边界（主动划死，不做的事明确写出来）](#二能力边界主动划死不做的事明确写出来)
- [三、技术依赖（实测版本）](#三技术依赖实测版本)
- [四、目录结构](#四目录结构)
- [五、协议与合规](#五协议与合规)
- [六、所有结论的标注规则](#六所有结论的标注规则)
- [七、快速开始（5 分钟，不需要板子）](#七快速开始5-分钟不需要板子)
- [八、AI Agent 层：模型做什么、不做什么](#八ai-agent-层模型做什么不做什么)
- [九、目标验收表（AC-01 ~ AC-10）](#九目标验收表ac-01--ac-10)
- [十、参赛提交材料](#十参赛提交材料)

---

## 零、先读这一节：我们不重写检测

平台已内置 `PCB_Dfm.checkDfm()`。**我们不去重写几何规则**——那既浪费、又会与官方判定不一致。
本项目的立场是：

> **检测采信官方，价值在决策与闭环。**

| 环节 | 谁做 | 我们的态度 |
|---|---|---|
| DFM/DRC 规则判定 | 嘉立创 EDA 官方引擎 | **采信**，不重写。保证与产线判定 100% 一致 |
| 违规定位到图元 | 官方返回 `obj1/obj2/globalIndex` + 我们补坐标与图层 | 直接使用，只补上下文 |
| **二维器件干涉** | **本项目** | 焊盘包络互压/压孔/出界；**不含三维高度与外壳**，产物里写死。板框优先取平台 `bbox_mm`，退化时把「按 (0,0) 起算」写进 `warnings` |
| **该改板还是该加钱** | **本项目** | 平台没有这个能力 |
| **改哪一处最便宜** | **本项目** | 全局组合优化 |
| **改完是否真的变好** | **本项目** | 写回 + 二次复核 |
| **一条命令出全套产物** | **本项目** | `scan`：判定 / 报告 / 一页纸 / 摘要 |

这条声明同时也是诚信声明：**凡是平台已有的能力，我们绝不宣称是自己的创新。**

---

## 一、核心创新：双账本 + 集合覆盖

### 1.1 为什么需要第二本账

同一个违规，有两条出路：

- **路径 A｜改版图**：零料费，但要花工时，且可能引入新违规
- **路径 B｜升工艺档**：加钱，不动设计，结果确定

如果只算**客户支出**，答案会系统性地偏向「升档」——因为一次加价往往比几小时工时便宜。
于是市面上大多数工具会把用户一律推向「加钱走特殊工艺」。

但站在板厂一侧，两个选项根本不等价：

| | 客户看到的 | 板厂实际承担的 |
|---|---|---|
| 改版图 | ¥0 + 8 小时 | 板子变好做，良率上升 → **净收益** |
| 升工艺档 | ¥60 + 0 小时 | 换线、调机、小批量特殊工艺、良率风险 → **¥60 可能盖不住** |

> **一个只优化「客户支出」的工具，会系统性地增加板厂成本。**
> 这正是我们要补的那本账。

所以我们同时输出两个数，并且默认**在双边都不变差**的前提下推荐：

```
客户账 customer = Σ 升档加价 + Σ 工时×费率 + Σ p_i · 客户返单自负
板厂账 factory  = Σ 档位固定成本(换线+单位+良率损失) + Σ p_i · 板厂返工成本
推荐规则：min  λ·customer + factory      （λ=1 等权；平局时优先 factory 低者）
```

平局优先 `factory` 低者这条不是随手写的：**改版图对客户和板厂都是净收益，升档只是账面便宜。**

### 1.2 为什么这不是「逐条选便宜的」

**升工艺档是整板一次性成本，改版图是每条违规单独成本，接受风险是概率性成本。**
三者量纲不同、作用域不同，所以最优解通常是三态并存的混合解：

```
升一档覆盖掉最贵的几条  +  手修便宜的几条  +  接受期望损失小于修复成本的那一条
```

这种解无法靠逐条比较得出，必须先枚举档位、再在档位内联合求解：

```
对每个档位 d：
    covered(d) = { i | measured_i >= capability(d, rule_i) }
    对剩余 i：比较  修复成本 r(i)  vs  接受期望 p_i·(客户返单 + 板厂返工)
    注意：严重违例不可接受 —— 硬约束，不参与权衡
取 min_d  λ·customer(d) + factory(d)
```

### 1.3 实测：推荐解同时打败两条直觉路线

demo 板（5 处违规，`cases/demo_3ph_motor`）实跑结果：

| 方案 | 客户账 | 板厂账 | 联合代价 |
|---|---|---|---|
| 标准工艺（全按基础档想办法） | ¥661 | ¥126 | ¥787 |
| **精细工艺（推荐）** | **¥194** | **¥366** | **¥560 ⭐** |
| 高精工艺（= 基线B 无脑升最高档） | ¥98 | ¥661 | ¥759 |
| 基线A：不升档，全部改版图 | ¥1,065 | ¥0 | ¥1,065 |

> **联合代价 ¥560，比全改版图省 ¥506（47%），比无脑升最高档省 ¥200。**
> 而且它并不是任何单侧的最优——单看客户账最高档更便宜，单看板厂账全改版图零成本。
> **双账本的意义就在这里：它找出的是唯一「双边都不变差」的点。**

复现：`python tools/ledger_demo.py --case demo_3ph_motor`
（会自动跑 AC-07 自检，输出 `PASS/FAIL`）

### 1.4 双账本是否真的在起作用（可验证）

用 λ 扫三个量级，推荐必须发生迁移。若始终不变，说明其中一本账没接上：

| λ | 含义 | 推荐 | 客户账 | 板厂账 |
|---|---|---|---|---|
| 0 | 只替板厂省钱 | 标准工艺（全修） | ¥1,065 | ¥0 |
| 1 | 等权（默认） | 精细工艺 | ¥194 | ¥366 |
| 10000 | 只替客户省钱 | 高精工艺 | ¥98 | ¥661 |

这条敏感度曲线是双账本有效性的直接证据，也是 `tests/` 里的一条断言
（`test_lambda_shifts_recommendation`）。

### 1.5 两种读者，两份交付物

同一份检测结果，新手和老手要的东西完全不同。硬塞一份文档给两边，两边都不满意：

| 读者 | 他要什么 | 给他什么 |
|---|---|---|
| **新手 / 首次下单** | 能不能下单？要改几处？花多少钱？下一步做什么？ | `onepager.html` 一页结论单 |
| **硬件老手** | 哪几条必须改、代价多少、能不能豁免、出处是哪条标准 | `report.html` + `ledger.md` + CLI |

**一页结论单**的视线顺序是刻意排的，一条都不能乱：

```
① 能不能下单   → 大徽章（可投产 / 有条件可投产 / 已签署豁免放行 / 不可投产）
② 要改几处     → 五个计数（必须改 / 建议改 / 可不改 / 已被覆盖 / 已签豁免）
③ 花多少钱多久 → 推荐方案 vs「客户最省那条」的对照，并说明为什么不推荐后者
④ 最该看哪几条 → 带「不改会怎样」，用后果说服，不用术语
⑤ 豁免与失效   → 谁签的字、担到哪天；过期/失配/多余的豁免单独用黄条点出来
⑥ 下一步       → 自动生成的行动清单，不是让人自己琢磨
⑦ 边界声明     → 主动写清不做什么
```

第 ⑥ 步是自动生成的：改版图几处、下单选哪一档、哪几处建议接受、改完点二次复核 ——
**它告诉用户的不是「哪里有问题」，而是「按什么顺序动手」**。

**一页单自己不做任何判断。** 结论、豁免、成本、推荐方案全部来自
`model/pipeline.py::analyze()`，与 CLI、SARIF、JSON 用的是同一次计算。
原因很实际：三处各自拼一遍流程，迟早在某处出现「一页单说已豁免、CLI 说必须改」——
这种矛盾一旦出现在答辩现场，再好的模型也没人信。现在它在结构上不可能发生，
并且有两条测试守着（`test_onepager_matches_cli` 逐项比对两份出口的数字，
`test_cli_sheet_is_byte_identical` 要求 `--sheet` 与单独渲染逐字节相同）。

一次扫描同时拿两种视图，不必跑两遍：

```bash
fabiloop check ./boards/rev3 --sheet out/rev3/onepager.html
```

第 ⑤ 项是豁免机制唯一的失败模式所在：**不是「没签」，而是「以为签了、其实没生效」**。
过期、板号不符、严重度升级、文件写坏，全都默认静默 —— 于是用户带着这个错觉下单。
所以这一块必须显式出现在一页纸上，且措辞不能柔化（「不是修好了，是有人签字承担了风险」）。

**规则人话字典**（`data/rule_glossary.json`，15 条）是这套东西的内容底座。每条规则六个字段：

| 字段 | 为什么必须有 |
|---|---|
| `plain` | 一句人话，≤30 字。新手看不懂「阻焊桥宽度 0.08 < 0.10」意味着什么 |
| `if_ignored` | 不改会怎样，要具体到"上电即短路"这种画面，不写"影响可靠性" |
| `exempt` | **什么情况下这不算问题** —— 没有豁免说明没做过工程 |
| `standard` | 出处（IPC 条款方向），专家第一个问题就是"凭什么" |
| `who_bears` | 后果由谁承担（板厂 CAM / SMT 良率 / 终端） |
| `fixes` | 可选改法，给的是选项不是命令 |

`exempt` 这一栏是本项目最容易被低估的部分。举三个真实例子：

- **阻焊桥**：同一网络的两个焊盘之间本就要连通，不需要阻焊桥 → 不该判违规
- **焊盘间距**：0.4mm pitch QFN 的间距是封装本身保证的，挪焊盘会改坏封装 → 应走细间距工艺档
- **板边铜距**：V-cut 拼板连接处、金属化半孔、有意设计的板边露铜 → 均不适用常规板边距

**不知道豁免规则的工具，会把这三类正常设计全报成违规**，用户用两次就不信它了。

另外，字典匹配不上时会返回「（未收录规则）」而不是静默丢弃 ——
**宁可显示"我不认识这条"，也不能让用户以为板上干净。** 这一点有测试守着
（`test_unknown_rule_is_flagged_not_dropped`）。

### 1.6 老手要的不是界面，是能塞进流水线的东西

硬件老手不会为了体检打开一个 GUI。他要的是不打断工作流的接口（`fabiloop` 即仓库根目录的
`fabiloop.cmd`，在 cmd 里可直接省略后缀；bash / Linux 下用 `python tools/cli.py` 等价替换）：

```bash
fabiloop check ./boards/rev3                       # 人看
fabiloop check ./boards/rev3 --format json         # 脚本吃
fabiloop check ./boards/rev3 --format sarif \
  --out gl.sarif                                   # GitHub Code Scanning / GitLab
fabiloop check ./boards/rev3 --gate serious --quiet # CI 门禁，只看退出码
fabiloop check ./boards/rev3 --sheet out/onepager.html  # 顺带出一页结论单
```

退出码有四个语义，刻意把「拒绝放行」单独拆出来：

| 码 | 含义 | 调用方该怎么做 |
|---|---|---|
| `0` | 通过（含「全部已豁免」） | 继续 |
| `1` | 未通过 `--gate` 门槛 | 修板或升档 |
| `2` | 用法或输入错误（含豁免文件不可读） | 改参数，别重试 |
| `3` | **拒绝放行**：官方 DFM 在本机不可执行 | 换私有化构建，或去板厂下单页判 |

`3` 不是「通过」，也不是「失败」——它是**没有结论**。标准（在线）构建不提供
官方 DFM 引擎，此时工具不出报告、不给放行，避免把「没测到」说成「没问题」。
这也是为什么 CI 里 7 个案例是 `exit 3` 却仍算跑通：拒绝本身可复现，见 `tools/replay.py`。

SARIF 走标准字段，不自造格式：规则进 `tool.driver.rules`，PCB 没有源码行号所以
坐标进 `properties`，已豁免项用**原生 `suppressions`**，指纹进 `partialFingerprints`
（让平台能跨次扫描去重）。

#### 豁免：这类功能做不好就是一个静默的后门

「忽略这一条」是几乎所有 DFM 工具都会加的功能，也几乎都会做错。三种死法：

| 死法 | 后果 |
|---|---|
| 绑「第几条」 | 板上加一个过孔，序号整体移位，**一处真实风险被一份写给别处的理由盖住，没人会发现** |
| 只要一个勾 | 半年后问「这条为什么不改」，答案是「不知道，当时勾了」 |
| 永不到期 | 特殊工艺、试产验证、客户指定 —— 这些理由都有保质期 |

所以 FabLoop 的豁免只有三条硬规则：**绑几何指纹、必须署名、到期即失效**。

```bash
# 必须给理由、签署人；严重项还必须给到期日
fabiloop waiver add ./boards/rev3 --id V1 \
  --reason "试产批次客户书面指定接受该处桥宽，量测确认无连桥，量产前必改" \
  --signer "王瑾瑞" --expires 2027-03-31
```

指纹 = `规则名 + 层 + 量化坐标`，**不含序号、不含实测值**。
不含序号是因为序号是位置不是身份；不含实测值是因为 0.080 → 0.075 仍不合格时，
这是同一处问题，不该变成「一条失效 + 一条新增」。

**最关键的一条：豁免不改善分数。**

```
分数 衡量「板子有多干净」 -> 豁免不改变它，因为板子一毫米没动
状态 衡量「能不能放行」   -> 豁免改变它，因为有人签了字
```

```
结论  已签署豁免放行   65/100 C
      必须改 0 · 建议改 4 · 已豁免 1（王瑾瑞）
      注：豁免不改善分数 —— 板子没变，变的是有人签字承担风险。
```

刻意不写成「可投产」：**绿色徽章属于「板子干净」，不属于「有人签字」。**
同理，被豁免的项在成本模型里走「接受风险」而不是「修复」：省下工时，
但返单期望成本仍然留在板厂账上 —— 豁免让风险换了责任人，没让它消失。

四类「匹配上了但不生效」全部单列上报，一条都不许静默：
已过期 / 严重度升高（签的是一般项、现在成了严重项）/ 板号不符 / 板号未知
（**「不知道是哪块板」不等于「就是这块板」**）。
反过来，被档位自然覆盖的豁免会被标成「可以删了」，豁免簿不会只增不减。

完整设计说明见 [`docs/WAIVER.md`](docs/WAIVER.md)。

#### 存量项目怎么接：棘轮，不是清零

老项目一上来就有几十条历史问题，要求先清完再接入等于不接入：

```bash
fabiloop check ./boards/rev3 --write-baseline .fabiloop/base.json   # 冻结存量
fabiloop check ./boards/rev3 --baseline .fabiloop/base.json \
  --fail-on-new                                                     # 只拦新增
```

基线按**指纹**比对，不按序号，也不看「这条被怎么处置」——
档位选择在两次运行之间可能变化，按处置比对会让同一处违例一会儿算新增、
一会儿算已修，基线彻底失去意义。

---

## 二、能力边界（主动划死，不做的事明确写出来）

**做**：阻焊桥、焊盘/孔间距、丝印压焊盘、板边与工艺边四类违规的
定位 → 双路径求解 → 择优 → 局部几何修复 → 写回 → 二次复核。

**原地修复已落地到什么程度**（E7，`tools/repair.py` + `tools/r_repair.js`）：

| 能做 | 怎么改 | 边界 |
|---|---|---|
| 孔环不足 | 加大过孔外径 | **不动孔径** —— 孔径由元件引脚决定，缩孔是换设计，且到货才发现 |
| 线宽不足 | 加宽该网络最细的那几条 | **不挪走线** —— 需要改拓扑的转入「需人工介入」 |

两条共有的约束：目标值按平台 0.1 mil 网格**向上**取整（该网格四舍五入，按 0.130 写会
存成 0.12954 mm 而修不到位），改完**从画布重新读取**复核，再重新抽取跑一遍预检。
实测一次完整闭环：预检 2 条 → 0 条（`cases/demo_repair/`，验证板由 `r_build_defect.js` 生成）。

**改完之后还有一道拓扑校验**（AC-04）：把修复前后的网表压成指纹比对，
只取「网络名 / 引脚数 / 过孔数」——线宽与孔径是修复本就要动的量，进指纹会让每次正常修复都误报。
指纹不一致即中止，并把现场写到 `out/<case>/failures/topology_<时间>.json`，不以「已修复」结案。
理由很简单：**只改几何、不动连接**这句话，得能被机器验证，不能只是注释里的承诺。

**不做，且必须明确拒绝**：

1. **不自动重布线**。任何需要改变网络拓扑的违规，一律标「需人工介入」并给出建议。
   自动重布线必然导致 DRC 爆炸，且不可解释。
2. **不做外壳结构干涉**。真干涉需要外壳 3D 模型，输入端没有这个数据。
   仅处理：器件高度包络、禁布区、板边距、连接器伸出版边、螺丝孔避让。
3. **不重写 DFM 规则引擎**。见第零节。
4. **不做钢网开窗与阻抗控制**。依赖厂商内部参数，拿不到可信数据，
   硬做只会产出「拍脑袋规则」，反而伤害可信度。

---

## 三、技术依赖（实测版本）

| 组件 | 版本 / 状态 | 用途 |
|---|---|---|
| 嘉立创 EDA 专业版 | 4.1.100（CLI 门槛 4.1.70） | 文档操作、DFM/DRC、图元读写 |
| `lceda-pro` CLI | 已装，`invoke` + `doc api` 可用 | 所有编辑器操作的唯一通道 |
| Python | 3.12 / 3.13（CI 双版本矩阵） | 宿主侧编排、成本求解、报告 |
| ngspice | 不需要 | 本项目不涉及仿真 |

**关键约束**：`.eprj3` 是文件夹化格式且与编辑器双向同步，
**严禁直接读写磁盘上的工程文件**，一切操作走 `lceda-pro invoke` + 扩展 API。

---

## 四、目录结构

```
FabLoop/
├── docs/
│   ├── PLAN.md              七周计划 + 目标验收表 AC-01..AC-10
│   ├── VERIFY.md            怎么用、怎么验：三条路径 + 三层验证 + 可证伪测试
│   ├── REPORT_SPEC.md       体检报告字段规范（十组字段）
│   ├── WAIVER.md            豁免设计：为什么绑指纹、要署名、要到期
│   ├── BENCH_PLAN.md        打板实测对照：A/B 两块板要怎么量
│   ├── ORDER_CHECKLIST.md   板厂对照速查卡（零成本，30 分钟）
│   ├── FEEDBACK_dfm_availability.md  DFM 接口错误语义不一致的反馈（给平台）
│   ├── oshwhub_article.md   立创开源硬件平台投稿稿
│   ├── architecture.svg     上面那张流程图（本文档引用）
│   ├── NOTES_units.md       R0 单位体系的三条证据与边界
│   ├── NOTES_platform.md    ⚠️ 平台陷阱清单（含「复制工程会写回原件」）
│   ├── SUBMISSION.md        参赛提交材料对照表 + 视频脚本 + 自查清单
│   ├── MODEL_INTEGRATION.md 模型接入与可复现运行记录（怎么跑、怎么验）
│   ├── CAPABILITY.md        能力对照：五条产品条件逐条「做到了/没做到」
│   ├── CASES.md             8 个可运行测试案例：安装/运行/预期
│   └── tasks/               给 CodeBuddy 的任务卡
├── agent/                   AI Agent 层：模型只解析意图与组织说明
│   ├── provider.py          OpenAI 兼容端点 + 录制回放（标准库，不装 SDK）
│   ├── intent.py            模型输出解析与校验：案例名/门槛/λ 越界即拒
│   ├── runtime.py           工具循环 + 数字审计 + 可回放运行记录
│   ├── memo.py              确定性备忘单：金额带 [价目]/[假设] 标签
│   ├── cli.py               run / replay / probe / demo
│   ├── skill/SKILL.md       Agent Skill 形态（WorkBuddy / Claude Code 可加载）
│   └── recordings/          离线运行记录（live=false，CI 与评审复算用）
├── model/
│   ├── power_spec.py        [已实现] 电气规格推定：载流/过孔/间距/峰值 双方法互校
│   ├── factory_ledger.py    [已实现] 双账本成本决策：覆盖矩阵 + 帕累托 + 联合推荐
│   ├── verdict.py           [已实现] 结论层：评分/分级/人话映射/一句话结论
│   ├── waiver.py            [已实现] 豁免簿：几何指纹 + 署名 + 到期失效
│   ├── pipeline.py          [已实现] 分析流水线：唯一入口 + 门槛判定（gate）
│   ├── units.py             [已实现] 单位体系：mil↔mm 唯一换算口 + 量级自检
│   ├── classify.py          [已实现] 器件分类与三相聚类：多证据投票 + 置信度
│   ├── mech.py              [已实现] 结构层：板框拼接/面积、孔分类、板边距（纯函数）
│   ├── dfm.py               [已实现] E5：官方采信通道 + 本地预检（线宽/孔环，非官方判定）
│   ├── bench.py             [已实现] E6：设计/预测/实测三方对照 + 量具能力判定（TUR）
│   ├── drc.py               [已实现] 官方 DRC 执行与违例归一化（可独立查板）
│   ├── rules.py             [已实现] 板厂规则集解析（JLCPCB 双面板实测）
│   ├── fabcheck.py          [已实现] 用规则集自查线宽/孔径/外径/孔环
│   ├── bom.py / centroid.py [已实现] BOM 合并、贴装坐标（含旋转规范化）
│   ├── assembly.py          [已实现] 二维器件干涉：焊盘包络互压/压孔/出界（不含 3D）
│   └── stencil.py           [已实现] 钢网开口与 IPC-7525 面积比（厚度是假设）
├── tools/
│   ├── check_env.py         环境自检（离线/在线/模型三套要求分开报）
│   ├── check_docs.py        文档一致性：测试数/话题/退出码/忽略规则/链接
│   ├── report.py            量化对照报告（md / html / json）
│   ├── ledger_demo.py       双账本决策 demo（含 AC-07 自检）
│   ├── onepager.py          一页结论单（纯渲染层，判断复用 pipeline）
│   ├── cli.py               [已实现] 命令行：check / scan / waiver / 基线 / 门槛
│   ├── assembly.py          [已实现] 二维干涉 CLI：--case 或 --payload，几何不混源
│   ├── emit.py              [已实现] 三格式输出：text / json / sarif
│   ├── probe_units.js       R0 单位探针（只在临时工程里跑，建板→写读→删板）
│   ├── extract.js           [已实现] E1~E5 探针：叠层/网络/器件/结构/DFM（全只读）
│   ├── extract.py           [已实现] E1~E5 抽取：换算 + 自洽校验 + 缺数据记账 + --dfm-out
│   ├── build_3ph_board.js   三相真值板生成器（临时工程，已知尺寸，验证相识别）
│   ├── build_e4_board.js    E4 真值板：60×40 mm 板框 + 四角 M3 孔 + 两连接器
│   ├── e4_add_outline_holes.js  给现有板补板框与安装孔（三相案例用）
│   ├── e4_bad_holes.js      E4 反面：孔贴边 0.05 mm / 孔心在板框外
│   ├── e4_lines_outline.js  E4 反面：删板框后的载荷（验证「无板框」不被渲染成 0×0）
│   ├── e5_probe_dfm.js      E5 探针：官方 DFM 可用性 + 三个接口的真实行为
│   ├── build_ab_pair.js     打板对照的 A/B 两块板（唯一差异：N12 过孔盘径 20→22 mil）
│   ├── open_board.js        按板名打开目标板（工程里有多块板时必须显式指定）
│   ├── e6_export_gerber.js  导出当前板 Gerber 并以 base64 带回（独立脚本无写盘权限）
│   ├── export_gerber.py     批量导出每块板的 Gerber zip + manifest（含三重自检）
│   ├── bench.py             [已实现] 打板实测对照 CLI：plan / check / pair
│   ├── verify_gerber.py     [已实现] Gerber 反算：孔径/钻孔 + 板框包含 + 单一变量比对
│   │                        （来源标注 [文件]，不是实测，不能填进实测列）
│   ├── drc.py / rules.py    [已实现] 官方 DRC 查板 + 板厂规则集读取 CLI
│   ├── components.py        [已实现] BOM / 贴装坐标 / 钢网开口导出 CLI
│   ├── fix_outline.py       [已实现] 镜像板框还原（默认只出计划，--apply 才动板）
│   ├── ab_cost.py           A/B 两条路线的成本对照（调用 factory_ledger，不手写数字）
│   ├── repair.py            [已实现] 原地修复 CLI：plan / apply（含二次复核与网格取整）
│   ├── r_repair.js          [已实现] 原地修复执行器：只加余量、只改盘径/外径，回读自检
│   ├── r_build_defect.js    造缺陷已知的验证板（环宽超差 + 走线过细），供修复回归
│   ├── r_probe_modify.js    探针：改已有图元的入口在哪（反射拿不到，见 NOTES 23）
│   ├── r_probe_units.js     探针：setter 的单位与存储网格（见 NOTES 24、25）
│   └── replay.py            [已实现] AC-08 复现校验：全部案例对各自 expected.json
├── .github/
│   ├── workflows/dfm.yml    SARIF 上传 + 棘轮门禁 + 复现校验 + 文档一致性 + Windows 冒烟
│   ├── CODEOWNERS           门禁文件（豁免/基线/档位表）需 owner 复核
│   └── dependabot.yml       依赖与 Actions 的周更 PR（不自动合并）
├── fabiloop.cmd             CLI 包装：等价于 python tools\cli.py，同样先探活 Python
├── verify.cmd               Windows 双击自检：13 项、三关，输出 ALL PASSED
├── tests/                   520 项校验，全部对业界对照表核过
├── data/
│   ├── process_tiers.json   工艺档位能力与成本参数（每项标来源与估算性质）
│   └── rule_glossary.json   规则人话字典 15 条（人话/后果/豁免/出处/改法）
└── cases/
    ├── demo_3ph_motor/      extract.json / intent.json / dfm_issues.json / waiver.json
    ├── demo_3ph_board/      自建三相真值板（60×50 mm，含四角安装孔、两连接器）
    ├── demo_e4_board/       E4 真值板（60×40 mm，尺寸/孔位逐项对齐设计值）
    ├── ab_asis/             打板对照 A 版（N12 环宽 0.127 mm，越界）+ 测量模板
    ├── ab_fixed/            打板对照 B 版（N12 环宽 0.152 mm，已整改）
    │   └── 两者 extract / design / measurements / dfm_official 四件套
    ├── demo_repair/         原地修复回归：环宽 0.127 + 走线 0.080 双超差，
    │                        修复后预检 2 → 0（由 tools/r_build_defect.js 生成）
    └── demo_e4_badholes/    同板加料的反面案例（孔贴边、孔出界）
```

**图例**：`[已实现]` 表示已跑通并有测试覆盖；未标记者为一次性探针或造板器，不单独宣称能力。

---

## 五、协议与合规

- 本项目代码 MIT 开源，见 `LICENSE`
- 不打包任何第三方二进制
- 工艺能力与价格数据只引用公开页面数值，并注明检索日期；**不复制厂商文档图表**
- 不使用任何其他参赛队伍的代码

## 六、所有结论的标注规则

报告中的每一条结论都必须带来源标签之一：

- `[官方]` 来自 `checkDfm()` 原始返回
- `[实测]` 本项目现场测量所得
- `[价目]` 来自公开价目表，标注检索日期
- `[假设]` 工程假设，必须写明验证方法

**没有来源标签的数字一律不允许出现在报告里。**

---

## 七、快速开始（5 分钟，不需要板子）

**不想敲命令？** 装好 Python 后，双击仓库根目录的 `verify.cmd`。
它会自己跑完 13 项检查（能不能跑起来 / 结论是不是算出来的 / Gerber 文件对不对），
逐项打印 `[PASS]` 或 `[FAIL]`，最后给一句总结。第 2 关会临时改动 3 个文件，
跑完自动还原，可反复运行。

前置：Windows + 嘉立创 EDA 专业版 4.1.70 以上（实测 4.1.100）+ Python 3.11~3.13
（本机 3.12.10，CI 跑 3.12 / 3.13 双版本矩阵，三处都全绿）。**第 1、3 关和第 2 关的大部分不需要 EDA**，只有 `extract.js` 那类编辑器内载荷才要求客户端开着。

```bash
git clone https://github.com/Benben-111X/FabLoop.git && cd FabLoop
python -m pip install -r requirements.txt pytest

python tools/check_env.py          # 环境自检：Python / EDA / CLI 端点 / 案例目录
python -m pytest tests/ -q         # 520 项，约 20 秒
```

**只要判定结果，不碰 EDA**——`cases/` 里已存好抽取载荷，纯离线可跑：

```bash
# 人读版一句话结论 + 逐条处置
python tools/cli.py check cases/demo_3ph_motor --gate serious --brief

# 流水线形态：SARIF 给 Code Scanning，棘轮门禁只拦新增严重项
python tools/cli.py check cases/demo_3ph_motor --gate serious \
  --baseline .fabiloop/base.json --format sarif --out out/fabiloop.sarif
python tools/cli.py check cases/demo_3ph_motor --gate serious \
  --baseline .fabiloop/base.json --fail-on-new --quiet

# 复现校验：全部 8 个案例对各自 expected.json（这就是 AC-08）
python tools/replay.py
```

**一条命令出全部产物**（判定 + 电性能报告 + 一页纸，有器件载荷时再加二维干涉）：

```bash
python tools/cli.py scan cases/demo_3ph_motor --out out/scan
#   verdict.json    与 check --format json 同源（同一次 Analysis）
#   report.md/.html 电性能与结构，第 1~9 节，不依赖官方 DFM
#   onepager.html   一页结论单
#   summary.md      这次扫描的索引：结论、产物、跳过了什么、口径
```

`check` 给一条结论，`scan` 给一套可交付的文件。判定只算一次 —— 一页纸与
`verdict.json` 用的是同一个 `Analysis`，所以「一页纸说放行、CLI 说必须改」在结构上不可能。

退出码：`0` 通过 / `1` 未过门槛 / `2` 用法或输入错误 / `3` 官方 DFM 不可用（**拒绝放行，不产出报告**）。

`3` 不是失败：没有官方判定就不许给「能不能投产」的结论。CI 里应当把它当「拒绝」，而不是「出错」。

**AI Agent 路径**——一句话需求进去，确定性备忘单出来：

```bash
# 不需要 Key：用仓库自带的离线记录复算全链路（CI 跑的就是这条）
python -m agent.cli demo

# 有 Key：真跑一次，并留下可回放的运行记录（详见 docs/MODEL_INTEGRATION.md）
python -m agent.cli probe --model deepseek-chat
python -m agent.cli run "这块板能不能直接下单？改板还是升档更划算？" \
  --model deepseek-chat --record out/agent/deepseek-chat.json
python -m agent.cli replay out/agent/deepseek-chat.json
python -m agent.cli row out/agent/deepseek-chat.json   # 记录 → 厂商表格行，不手抄
```

**打板对照（E6）**——先看该量什么，再填实测值：

```bash
python tools/bench.py plan  --case cases/ab_asis    # 量什么、用什么量、量具够不够格（TUR）
python tools/bench.py check --case cases/ab_asis    # 没填实测值时输出「未测」，不冒充通过
python tools/bench.py pair  --a cases/ab_asis --b cases/ab_fixed   # A/B 逐字段比对，证明单一变量

# 板子还下单之前就能做的一步：读导出的 Gerber，看设计值是否真的进了文件
# 注：两块 Gerber 包已入库（out/order/），sha256 由 manifest 锁定，下载即可复核
python tools/verify_gerber.py --a out/order/FabLoop_AB_ASIS_gerber.zip \
  --b out/order/FabLoop_AB_FIXED_gerber.zip --case cases/ab_asis
```

**原地修复（E7）**——把预检条目真的改到板上，改完重新抽取复核：

```bash
# 1) 先看要改什么，不动板子
python tools/repair.py plan --case cases/demo_repair

# 2) 执行（--dry-run 只报会改哪些对象；真改要开着的会话）
python tools/repair.py apply --case cases/demo_repair --session <会话uuid>
```

`apply` 会自动接着跑「重新抽取 + 重新预检」，并打印逐条对照：

```
预检条数：修复前 2 → 修复后 0

| 目标 | 修复前 | 修复后 | 下限 | 结论 |
| N12 trace_below_baseline | 0.08    | 0.1016  | 0.1  | 达标 |
| N12 ring_below_baseline  | 0.127   | 0.13208 | 0.13 | 达标 |
```

修复只做**加余量**方向的改动：孔径只在低于板厂最小机械钻孔时放大（元件焊盘的孔是机械约束，不动），
孔环与外径只增不减，线宽不足只加宽（不挪走线）。目标值还要把「取整后的孔」往前传递，
否则孔与外径各自取整后，环宽会差 0.00046 mm 而不达标。目标值一律按平台的 0.1 mil 存储网格**向上**取整 ——
这个网格是四舍五入的，按 0.130 直接写会存成 0.12954 mm，修完仍不达标
（见 `docs/NOTES_platform.md` 第 24 条）。

产物默认写 `out/bench/<case>/`、`out/repair/<case>/`，不污染 `cases/`。

**二次复核与规则自查**——修复前后都能独立跑，不依赖修复命令的自报值：

```bash
python tools/drc.py  check --project <*.eprj3> [--precheck cases/<case>/dfm_issues.json]
python tools/rules.py show  --project <*.eprj3> --out out/rules.json
```

`drc.py` 读的是官方 `PCB_Drc.checkDetailed()`，输出 `passed/failed` 与逐条违例；
`rules.py` 读板厂规则集，供 `repair.py plan` 一起收要求。实测发现：预检 0 条也可能
官方 DRC 1 条（线宽 0.1016 < 板厂 0.127），所以两者不能互相替代。

**贴装交付物**——BOM、贴装坐标、钢网开口一次导出；坐标会与板框 bbox 核对：

```bash
python tools/components.py export --project <*.eprj3> --out out/components
```

555 原板实测：10 个 BOM 行、9 个贴片件、24 个钢网开口，9/9 贴片坐标落在板框内；
钢网厚度 0.12 mm 是**假设**（平台无此字段），面积比结论随厚度变化，报告里已标注。

### 什么时候必须开着 EDA 客户端

`tools/extract.js` 及 `build_*.js` / `e4_*.js` / `e5_*.js` / `e6_export_gerber.js`
都是在编辑器里跑的载荷，必须经 `lceda-pro invoke` 执行，且**要求客户端已打开目标工程**。
纯 Python 部分（`cli.py` / `bench.py` / `report.py`）只吃 `cases/` 里的 JSON，不需要客户端。

> `cases/**/*.eprj3` 与 `out/*` 被 `.gitignore` 排除：EDA 工程原文件许可不明，
> 生成产物可重建。**克隆下来没有 `.eprj3` 是正常的**，离线路径不依赖它。

### 三个最常见的失败

| 现象 | 原因 | 处理 |
|---|---|---|
| `dfm 数据缺失：拒绝给出放行结论` | `cases/<case>/dfm_issues.json` 不存在 | 这是**有意设计**，没有 DFM 数据不许放行。先跑 `e5_probe_dfm.js` 采信，或用 `--dfm-replay` 回放 |
| `getDfmRules()` 抛「仅在私有化构建可用」 | 官方 DFM 判定在非私有化构建下不可用 | 属平台限制，非本项目缺陷；见 `docs/FEEDBACK_dfm_availability.md` |
| 打开工程超时 / 恒返回 `notLoaded` | `getDocumentReadyState()` 必须传 tabId，无参恒为未加载 | 先 `openDocument()` 取 tabId，再 `waitForDocumentReady(tabId, 30000)` |

---

## 八、AI Agent 层：模型做什么、不做什么

赛道要求「须接入大模型」。这句话很容易变成贴标签，所以先把边界划死：

| 环节 | 谁做 | 说明 |
|---|---|---|
| 把中文需求翻成结构化调用 | **模型** | 选案例、选门槛、给 λ 与片数 |
| 把结果讲成三句人话 | **模型** | 写出的数字必须在工具输出里，否则整段丢弃 |
| DFM 判定 / 评分 / 金额 / 门槛 | **确定性代码** | `model/` 与 `tools/`，一行都不经过模型 |
| 写回与二次复核 | **确定性代码** | 只做加余量方向，改完比拓扑指纹 |

```
用户需求 → 模型挑工具(list_cases → analyze) → 管线算出结论 → 模型写说明
        → 数字审计 → 模板渲染备忘单 → 落运行记录(可回放)
```

**为什么值得这样拆**：模型转述数字会变形，而本项目的全部价值就是「数字站得住」。
所以模型只出现在两端，中间那段是可复算的代码。模型若编数（例如「能省 37%」），
`agent/runtime.py` 的数字审计会整段丢弃说明，并在备忘单里写明原因——
这条有测试钉住：`python -m pytest tests/test_agent.py -q -k fabricated`。

五个命令：

```bash
python -m agent.cli probe   --model deepseek-chat   # 端点与 Key 是否通
python -m agent.cli run     "这块板能不能直接下单？"  # 真跑一次（需 Key）
python -m agent.cli run     "…" --record out/run.json  # 留下可回放记录
python -m agent.cli replay  out/run.json            # 无 Key 复算，比对备忘单指纹
python -m agent.cli row     out/run.json            # 记录 → 厂商表格行（含模型版本与日期）
python -m agent.cli demo                            # 用仓库自带离线记录复算
```

`replay` 会重跑整条确定性管线，把新备忘单的 sha256 与记录里的比对：
**案例数据或代码任何一处变了都会不一致**。这就是「可复现运行记录」的机器定义。

> 仓库自带的 `agent/recordings/demo_3ph_motor.json` 是 `live=false` 的**离线夹具**，
> 只用于 CI 与无 Key 复算，**不是厂商实测记录**。真实记录必须自己跑一次 `--record` 生成。
> 详见 [docs/MODEL_INTEGRATION.md](docs/MODEL_INTEGRATION.md)。

`agent/skill/SKILL.md` 是同一套能力的 Agent Skill 形态，可被 WorkBuddy / Claude Code 这类宿主直接加载。

## 九、目标验收表（AC-01 ~ AC-10）

完整版（含每条的证据命令与补法）在 [docs/PLAN.md](docs/PLAN.md) §三。这里给结论：

| 编号 | 验收项 | 通过标准 | 状态 | 证据 |
|---|---|---|---|---|
| AC-01 | 采信一致性 | 违规数量与内容 100% 一致，只增标签 | 🟢 | `pytest tests/test_dfm.py -q` |
| AC-02 | 定位精度 | 抽查 10 条，误差 ≤ 1 mil | 🔴 未做 | 样本不足 + 抽取产物无焊盘级 ID，见 PLAN §三 |
| AC-03 | 修复安全性 | 目标消除、无新增、工程可开 | 🟡 到预检层 | `pytest tests/test_repair.py -q` |
| AC-04 | 拓扑不变 | 修复前后网表指纹一致 | 🟢 | `pytest tests/test_repair.py -q -k topology` |
| AC-05 | 档位映射有效 | 改档后重跑，目标消失且无新增 | 🟡 验不了 | 依赖私有化构建，同 `exit 3` |
| AC-06 | 成本可解释 | 100% 数字带来源标签 | 🟡 四条出口都已带标签，档位 URL 未补 | text / 备忘单 / 一页纸 / 报告里每笔金额带 `[假设]`，各有守卫测试；`data/process_tiers.json` 的 `source_*` 仍为空，所以没有一项能标 `[价目]` |
| AC-07 | 择优优于朴素解 | 优于全改版图且优于全升档 | 🟢 | `python tools/ledger_demo.py` |
| AC-08 | 一键复现 | 三案例跑通，输出与基准一致 | 🟢 | `python tools/replay.py` → 8/8 |
| AC-09 | 拒绝能力 | 需重布线的 100% 标人工，误改 0 | 🟢 | `pytest tests/test_factory_ledger.py -q -k manual` |
| AC-10 | 合规 | 无第三方二进制/代码，来源齐全 | 🟢 | CI 的二进制 grep + `tests/test_order_package.py` |

状态只有三种：🟢 现在就能当场复算 / 🟡 代码在但验证手段不完整 / 🔴 该做没做。
**不许把「没测」写成「通过」**——这张表难看的地方，正是它可信的原因。

> 「选定板厂与工艺边界 → 一键扫描 → 定位到焊盘/过孔 → 求最优闭环 → 原地修复与二次复核
> → 交付工程与报告」这类产品条件的逐条对照（做到了哪几条、差在哪、怎么补），
> 见 [docs/CAPABILITY.md](docs/CAPABILITY.md)。

## 十、参赛提交材料

| 材料 | 位置 | 状态 |
|---|---|---|
| 开源仓库（公开） | https://github.com/Benben-111X/FabLoop | ✅ |
| 中文 README + 目标验收表 | 本文档 + 第九节 | ✅ |
| 连续真实的提交记录 | 仓库 History | ✅ |
| ≥3 个可运行测试案例（安装/命令/预期） | [docs/CASES.md](docs/CASES.md)（8 个） | ✅ |
| 模型接入 + 可复现运行记录 | [docs/MODEL_INTEGRATION.md](docs/MODEL_INTEGRATION.md) §五；实测记录 `out/agent/deepseek-chat.json` | ✅ DeepSeek（服务端返回 `deepseek-flash`），`live=true`，可离线 `replay` |
| 演示视频（场景/操作/完成情况） | 脚本见 [docs/SUBMISSION.md](docs/SUBMISSION.md) §五 | ⬜ 待录制 |
| 统一话题 `#嘉立创EDA AI生态热身赛` | 本文首屏 + 视频简介 | ✅ |

提交前的完整检查清单（含 9 条命令 + 人工确认项）见 [docs/SUBMISSION.md](docs/SUBMISSION.md) §六。
