# poweragent

一句话电源需求 → 一个可编辑、可跑 DRC 的嘉立创EDA 工程。

## 何时调用

用户提出「12V 转 3.3V、2A」这类电源设计需求，或需要 Buck / Boost / LDO 的原理图、
参数计算、器件选型时使用。也适用于「这个电感取多大」「分压电阻怎么配」这类单点提问。

## 能力边界

- **算**：占空比（含效率与理想两种口径）、电感量、饱和电流需求、输出电容、反馈分压、效率估算
- **选**：从本地器件表按计算值选型，主控输入电压与输出电流超范围直接拒绝
- **画**：调用 `lceda-pro` CLI，把电路画进 `.eprj3` 文件夹工程——放器件、标位号、连线、写网络名、保存、跑 DRC
- **问**：自然语言需求解析，规则优先，规则判不出才交给模型；模型输出逐字段校验

## 调用方式

```bash
python -m poweragent calc     --vin 12 --vout 3.3 --iout 2    # 只算，不需要客户端
python -m poweragent validate --topology buck --vin 12 --vout 3.3 --iout 2
python -m poweragent gen      --topology buck --vin 12 --vout 3.3 --iout 2 --project MyBoard
python -m poweragent ask      "两节锂电池升到5V、1A" --explain --report plan.md
```

`gen` 需要本机安装嘉立创EDA 专业版且 `lceda-pro` 在 PATH；其余命令不需要。

## 输出

- 命令行：参数表、校验结论、逐条引线与自检结果、退出码（0 成功 / 2 拒绝 / 3 生成失败）
- 工程：`%USERPROFILE%\Documents\LCEDA-Pro\projects\<工程名>\`
- 报告：`--report` 指定的 Markdown，数字全部来自代码，模型文字单独成节

## 明确不做

- Buck-Boost 与隔离拓扑：只给判断，不生成工程
- 应力裕量（电感饱和电流、电容 ESR/耐压、二极管反压）：器件库缺参数，只校验容值与感值
- 真实网表推导：连通性依靠网络名隐式完成

## 失败时的行为

报错并给出退出码，不返回「看起来正常」的结果：器件表无合适档位、主控超额定、
引脚朝向不支持、同名工程已存在，都会明确失败而不是降级输出。
