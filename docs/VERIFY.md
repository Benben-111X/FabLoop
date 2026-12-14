# 怎么用，怎么验

这份文档回答两件事：**别人拿到仓库怎么用**，以及**你（或评审）怎么验证它没在骗人**。

两个问题分开写，是因为它们不是一回事。
「跑通了」只是第一层；一个工具可以每次都跑通、每次都输出漂亮结论，而结论其实是编的。
所以第二层必须是**可证伪的测试**：故意把输入改坏，看它会不会报警。

> **不习惯命令行？** 装好 Python 后双击仓库根目录的 `verify.cmd`。
> 它把下面第 1～3 关全部自动跑一遍，逐项打印 `[PASS]` / `[FAIL]`，最后给一句结论。
> 第 2 关需要临时改动 3 个文件，脚本用 `try/finally` 保证跑完还原，可反复执行。

---

## 一、三条使用路径

### 路径 A：只看判定结论（不需要 EDA，不需要板子）

适用：评审、想快速判断有没有价值的人、CI。

```bash
git clone https://github.com/Benben-111X/FabLoop.git && cd FabLoop
python -m pip install -r requirements.txt

python tools/cli.py check cases/demo_3ph_motor --gate serious --brief
```

预期看到：

```
FabLoop 体检 · demo_3ph_motor
60.0×45.0 mm · 4 层 · 5 片 · rev1.0-3ph

结论  有条件可投产   89/100 B
      已解决 2 · 必须改 0 · 建议改 2 · 可不改 1
```

这条路径**完全离线**：`cases/` 里已存好抽取载荷，工具不启动 EDA、不读你的工程。

### 路径 B：接自己的板子（需要嘉立创 EDA 专业版）

适用：真要用它体检自己的工程。

```bash
# 1) 打开工程，拿到会话 id
lceda-pro open 你的工程.eprj3

# 2) 抽取工程数据（只读，不改板）
python tools/extract.py --session <会话uuid> --out cases/my_board/extract.json

# 3) 跑判定
python tools/cli.py check cases/my_board --gate serious --brief
```

什么时候会拿到退出码 `3`：官方 DFM 引擎只在**私有化构建**里提供。
标准（在线）构建下工具会明确拒绝放行，且**不产出报告**——
它宁可说「我没测到」，也不会把「没测到」写成「没问题」。

### 路径 C：接进 CI（不需要 EDA）

```bash
python tools/cli.py check cases/<name> --gate serious \
  --baseline .fabiloop/base.json --fail-on-new --quiet
```

`--fail-on-new` 是棘轮门禁：只拦**新增**的严重项，不追究历史存量。
这样第一次接入不会因为老问题全红，而新引入的问题一定拦得住。

---

## 二、三层验证：从「能跑」到「可信」

### 第 1 层：能不能跑起来

| # | 命令 | 预期 | 不符合说明什么 |
|---|---|---|---|
| 1 | `python tools/check_env.py` | 退出码 `0`；无 EDA 时为 `[warn]` 但仍 `0` | 若为 `1`，是 Python 版本或 `cases/` 缺失，与 EDA 无关 |
| 2 | `python -m pytest tests/ -q` | `509 passed` | 环境缺依赖，或仓库不完整 |
| 3 | `python tools/replay.py` | `8/8 个案例与基准一致` | 判定结果与入库基准不一致，属实质问题 |
| 4 | `python tools/cli.py scan cases/demo_3ph_motor --out out/scan` | 退出码 `0`；`out/scan/` 下 5 个产物 | 少文件 = 「一条命令交付全套」这句话不成立 |
| 5 | `python tools/assembly.py --payload tests/data/components_555_raw.json --out out/asm` | 退出码 `0`；`11 个器件 · 0 处疑似` | 载荷解析或包络几何坏了 |

在第 1 层，**没装 EDA 也能全部通过**。这是刻意的：
把 EDA 当硬性前置，会把只想看结论的人挡在门外。

### 第 2 层：结论是不是由数据算出来的

这一层用「故意破坏输入」来验证。三处破坏都做过，结论如下。

> **这三处破坏已经自动化了**，不需要你手动做：`verify.cmd`（Windows 双击）或
> `python tools/verify_all.py` 会把三处全部做一遍，并在 `try/finally` 里保证还原。
> 下面给的是**手动单做某一条**的方法，用于你想亲眼盯着某一步的时候。
> 命令里刻意只用了 `python`，不用 `cp` / `/tmp` —— 这样在 cmd、PowerShell、bash 里都能原样粘贴。

**破坏一：把违规清空，结论应变满分**

```bash
python -c "import shutil;shutil.copy('cases/demo_3ph_motor/dfm_issues.json','.bak_issues.json')"
python -c "import json,pathlib;p=pathlib.Path('cases/demo_3ph_motor/dfm_issues.json');d=json.loads(p.read_text(encoding='utf-8'));d['issues']=[];p.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding='utf-8')"
python tools/cli.py check cases/demo_3ph_motor --gate serious --brief
python -c "import shutil;shutil.move('.bak_issues.json','cases/demo_3ph_motor/dfm_issues.json')"
```

实测结果：`结论 可投产 100/100 A`，`必须改 0`。

若清空后仍是 89 分，说明分数是写死的模板，不是算出来的。

**破坏二：改基准里的分数，复现校验应变红**

```bash
python -c "import shutil;shutil.copy('cases/demo_3ph_motor/expected.json','.bak_expected.json')"
python -c "import json,pathlib;p=pathlib.Path('cases/demo_3ph_motor/expected.json');d=json.loads(p.read_text(encoding='utf-8'));d['report']['verdict']['score']=99;p.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding='utf-8')"
python tools/replay.py
python -c "import shutil;shutil.move('.bak_expected.json','cases/demo_3ph_motor/expected.json')"
```

实测结果：`[FAIL] demo_3ph_motor`，明确指出 `verdict ... ≠ 基准`，`exit=1`。

若改基准后仍报「一致」，说明比对逻辑没在比。

**破坏三：改下单包的 sha256，包校验应变红**

```bash
python -c "import shutil;shutil.copy('out/order/manifest.json','.bak_manifest.json')"
python -c "import json,pathlib;p=pathlib.Path('out/order/manifest.json');d=json.loads(p.read_text(encoding='utf-8'));d['boards'][0]['sha256']='0'*64;p.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding='utf-8')"
python -m pytest tests/test_order_package.py -q
python -c "import shutil;shutil.move('.bak_manifest.json','out/order/manifest.json')"
```

实测结果：`test_each_board_matches_manifest` 失败，并打印文件真实 sha256 与清单不符。

若改成全 0 仍通过，说明清单校验形同虚设。

> 三处破坏做完都要恢复，并确认 `git status` 干净。恢复后重跑
> `pytest` 与 `replay` 应回到 `509 passed` / `8/8`。
> 万一中途中断没恢复，`git checkout -- cases/ out/` 可一键还原（这三个备份文件都在这两个目录之外）。

### 第 3 层：结果能不能被别人独立复现

| # | 命令 | 预期 |
|---|---|---|
| 4 | `python tools/verify_gerber.py --a out/order/FabLoop_AB_ASIS_gerber.zip --b out/order/FabLoop_AB_FIXED_gerber.zip --case cases/ab_asis` | 板框 60×50 mm；铜 60 点、孔 10 个，**0 个落在板框外**；「恰好 1 处变更」 |
| 5 | `python -m pytest tests/test_order_package.py -q` | `3 passed`（bytes / sha256 / 成员清单 / CRC / GKO 存在性） |
| 6 | `python tools/bench.py check --case cases/ab_asis` | 未填实测值时全项「未测」，**不冒充通过** |

第 4 项是这里最硬的一条：它不读工具自己的报告，而是**直接解压 Gerber 文件**，
从坐标算板框、从铜点算落点。Gerber 是制造真值——工具说改了什么，文件里就得真的是什么。

---

## 三、怎么判断「它没在骗人」

三个可观察的信号，比任何自述都可靠：

1. **它会不会说「我不知道」**
   `exit 3`、`未测`、`校验不成立`、`需人工介入`——这些词出现得越多，可信度越高。
   一个从不承认「测不到」的工具，它的「通过」也不值钱。

2. **它的结论变不变**
   清空违规应满分、加一条严重项应变差、改基准应报错。
   结论不随输入变的工具，本质上是在输出常量。

3. **它的数字有没有出处**
   每笔金额带 `[价目]` / `[假设]` 标签；每个阈值指向板厂规则集；
   每个尺寸标注是设计值、预测值还是实测值。没有裸数字。

---

## 四、已知边界（这些不是 bug）

| 边界 | 表现 | 原因 |
|---|---|---|
| 官方 DFM 不可用 | 7 个案例 `exit 3` | 官方引擎仅私有化构建提供；拒绝放行是正确行为 |
| 14 项实测值为「未测」 | `bench.py check` 全项 unresolved | 本轮不计划打板，是明确取舍 |
| 需重布线的违规 | 标「需人工介入」 | 自动重布线必然 DRC 爆炸且不可解释 |
| A/B 板未上机 | 无实物测量数据 | 同上，未下单 |

---

## 五、一句话版本

```bash
python tools/check_env.py && python -m pytest tests/ -q && python tools/replay.py
```

三条都过，说明这套东西在你机器上是活的；
再挑「破坏一」做一次，说明它是**活的且诚实**的。
