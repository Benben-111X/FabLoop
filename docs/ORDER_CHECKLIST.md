# 板厂对照速查卡（零成本，30 分钟）

> 目的：拿到**板厂下单页**对 A/B 两块板的真实 DFM 提示，填进 `cases/ab_*/dfm_official.json`，
> 然后让 `bench.py` 判定我们的预检是「一致」还是「误报 / 漏报」。
> **这一步不花钱**——上传、看结论即可，不用付款下单（真下单是第二步，见 §7）。

---

## 1. 传什么

| 版本 | 文件 | 大小 | sha256（前 16） | 单一变量 |
|---|---|---|---|---|
| A `ab_asis` | `out/order/FabLoop_AB_ASIS_gerber.zip` | 30,928 B | `28d5d0750bfd1710` | N12 过孔 孔 10 mil / **盘 20 mil** → 环宽 0.1270 mm |
| B `ab_fixed` | `out/order/FabLoop_AB_FIXED_gerber.zip` | 30,977 B | `e32119d2945652ea` | N12 过孔 孔 10 mil / **盘 22 mil** → 环宽 0.1524 mm |

两包各 15 个成员（7 个 Gerber 层 + 3 个钻孔 + 飞针测试 + 下单必读），CRC 已自检通过。
**A 与 B 的差别只有 N12 那一个焊盘直径**，其它 534 个字段完全一致——传的时候别搞混。

### 上传之前先自证一遍（1 分钟，不用板子）

```bash
python tools/verify_gerber.py --a out/order/FabLoop_AB_ASIS_gerber.zip \
  --b out/order/FabLoop_AB_FIXED_gerber.zip --case cases/ab_asis
```

实测输出：`替换：A 的 [C 0.508] → B 的 [C 0.5588]`，`✓ 恰好 1 处变更，满足「单一变量」`。

这一步读的是 **Gerber 里真正写了什么**（来源 `[文件]`），能证明「设计里的 20/22 mil 确实进了文件」。
它**不能**替代实测——板子做出来偏不偏仍要靠量，两者别混。顺带提醒：两份 GTL 里各有一支
**未使用**的孔径定义（A 是 `R 1.9095X3.99999`，B 是 `C 0.8146`），直接 diff 文件会看到它们，
那不是设计差异，是生成器的空定义。

## 2. 两单用同一套参数

| 项 | 值 |
|---|---|
| 尺寸 | 60.0 × 50.0 mm（Gerber 自带板框，别手动改） |
| 层数 | 2 |
| 板厚 | 1.6 mm |
| 数量 | 5 片（对照用，不用多） |
| 工艺档 | **标准工艺**（这是 A 版能不能过的关键：标准档要求环宽 ≥ 0.130 mm） |
| 表面处理 / 阻焊颜色 | 默认即可，不影响 DFM 结论 |

## 3. 上传后抄什么（原话，别改写）

下单页的 DFM 提示里，把这四样抄进 `cases/ab_asis/dfm_official.json`（B 版同理）：

| 字段 | 填什么 |
|---|---|
| `checked_at` | 当天日期，如 `"2026-12-13"`。**留 `null` 就表示「还没做」**，bench 会输出「未做」，不会当成「没拦」 |
| `flagged` | 板厂有没有拦住：`true` / `false` |
| `items` | 逐条抄原文，一条一个对象。**不要翻译、不要归并、不要补我们的规则名**——这层要和我们的预检逐字对照 |
| `price_note` | 两版报价是否相同。不同就记下差额——那说明 `data/process_tiers.json` 的量级估算要改 |

`items` 每条建议形状（字段名可自定，但同一 case 内保持一致）：

```json
{ "severity": "warning", "code": "过孔环宽", "text": "N12 过孔环宽 0.127mm 低于标准工艺 0.130mm" }
```

不确定的字段就留空并写一句备注，**不要猜**。

## 4. 填完跑这三条

```bash
python tools/bench.py check --case cases/ab_asis
python tools/bench.py check --case cases/ab_fixed
python tools/bench.py pair  --a cases/ab_asis --b cases/ab_fixed   # 顺带复核 A/B 仍只差一个变量
```

产物写 `out/bench/<case>/`（不会污染 `cases/`）。

## 5. 判定四态怎么读

| verdict | 含义 | 该做什么 |
|---|---|---|
| `agree_flag` | 一致（都拦） | 预检可信，可以拿去当门禁用 |
| `agree_clear` | 一致（都不拦） | 同上，但记得 A/B 里至少有一版应该被拦，两版都 clear 说明标准档参数写错了 |
| `false_positive` | 我们拦、板厂不拦 | 预检过严，阈值要放宽，否则会误伤 |
| `false_negative` | **板厂拦、我们没拦** | **最严重**：这是会流出到产线的漏洞，必须补规则 |

> 只有 `agree_*` 才允许在下游出现「与板厂判定一致」的措辞。
> `false_negative` 一旦出现，`README` 里关于预检能力的表述要同步改，别只改代码。

## 6. 量具：有一项现在判不了

实物到货后要填 `measurements.json`。`bench.py plan --case cases/ab_asis` 会把每项该用什么量、
量具够不够格列出来。关键一条：

- **N12 过孔环宽**：阈值 0.020 mm，显微镜 ±0.015 mm → **TUR = 1.33，判不了**（TUR < 2 不许出 pass）
- 想判得了只能上**切片 + 金相**（±0.005 mm，TUR = 4.0）
- 送切片了就把该项 `instrument` 填 `cross_section`，同一项立刻从「判不了」变「可以判」

其余项卡尺（±0.02）/ 针规（±0.01）/ 显微镜（±0.015）都够。量具预算：只买卡尺 ~¥135，含显微镜 ~¥335。

## 7. 真下单（可选，自付）

对照做完、确认 A 版确实被拦之后，再决定要不要真打：

- 5 片 A + 5 片 B，60×50 mm / 1.6 mm / 2 层，估 **¥60~75**
- 目的不是拿板子用，是**拿到实测值去校核预测**：`bench.py check` 里 14 项现在全是「未测」

## 8. 别做的事

- 别把下单页截图 / 报价页 PDF 提交进 git（`.gitignore` 已排除 `*.png` / `*.pdf`，别用 `-f` 绕过）
- 别改 `cases/ab_*/design.json` 里的设计值来「凑」实测——设计值是造板脚本的常量，改之前先改脚本
- 别在两版报价不同时只记一个数，差额本身就是结论
