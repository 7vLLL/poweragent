# poweragent

输入一行电源需求，输出一个能直接改、能直接下单的嘉立创EDA 工程。

参赛话题：`#嘉立创EDA AI生态热身赛`
赛道：AI Agent 赛道

> 立项：2026-12-06　仓库建立于赛事期间

---

## 现在做到哪了

**已验证的技术前提**（详见 [`docs/技术验证报告.md`](docs/技术验证报告.md)）

- 器件电气参数可获取：`lib_Device.getByLcscIds` 返回结构化的中文键值参数
- 引脚坐标可获取：`getAllPinsByPrimitiveId` 返回绝对坐标，可精确落线
- 生成流程可自动完成：单次调用 15 秒跑完建工程→放器件→连线→保存

**已实现并测试**

| 模块 | 内容 | 测试 |
|---|---|---|
| `poweragent/devparam.py` | 解析器件参数字符串，支持 `100nF` / `4.7uH` / `1.2A` 等单位换算 | 14 项 |
| `poweragent/calc.py` | Buck / Boost / LDO 参数计算与拓扑推荐规则 | 16 项 |
| `poweragent/builder.py` | 把设计规格画成 `.eprj3` 工程，并跑 DRC 自检 | 20 项 |
| `poweragent/devices.py` | 本地器件表：精确器件名、料号、实测参数、引脚功能 | 6 项 |
| `poweragent/circuits.py` | LDO / Buck / Boost 三类拓扑的连接模板 | 4 项 |

**三类拓扑端到端跑通，DRC 全部 0 违例**

| 拓扑 | 器件 | 网络 | 结果 |
|---|---|---|---|
| LDO（AMS1117-3.3） | 3 | 3 | DRC 0 违例 |
| Buck（TPS54302） | 7 | 6 | DRC 0 违例，18 条引线 |
| Boost（MT3608 + SS34） | 7 | 5 | DRC 原始 1 条（NC 脚悬空），按设计意图过滤后 0 违例 |

主控芯片按**功能名**连接（`U1.VIN` / `U1.SW` / `U1.FB`），不按引脚号——库里的 `pinName` 本身就是功能名，换一颗引脚编号不同的同功能芯片，连接表不用改。

```bash
python -c "
from poweragent.builder import Part, Net, Spec, run, summarize_drc
spec = Spec('LdoV2',
  parts=[Part('U1','AMS1117-3.3_C6186',300,300),
         Part('C1','CC0603KRX7R9BB104',150,400),
         Part('C2','CC0603KRX7R9BB104',450,400)],
  nets=[Net('VIN',['C1.1','U1.3']),
        Net('GND',['C1.2','U1.1','C2.2']),
        Net('VOUT',['C2.1','U1.2','U1.4'])])
r = run(spec)
print(summarize_drc(r.get('value',{}).get('drcPass')))
"
```

**未实现**

- 自动选型（器件表已建，但选型逻辑未写）
- 模型接入（需 API key）
- 多方案权衡与设计报告
- 电感、电阻、二极管取不到参数，无法校验饱和电流与耐压裕量

---

## 运行

无第三方依赖，Python 3.10+。

```bash
# 全部测试（应为 58 项通过）
python -m unittest discover -s poweragent/tests

# 单看某个算例
python -c "
from poweragent.calc import buck_calc, recommend_topology
print(recommend_topology(12, 12, 3.3, 2))
r = buck_calc(12, 3.3, 2)
print(f'占空比 {r.duty:.3f}, 电感 {r.inductance_h*1e6:.2f}uH, Isat>={r.required_isat_a:.2f}A')
"
```

---

## 设计原则

**规则先行，模型兜底。** 占空比、电感量、反馈电阻这类有闭式解的，一律用公式算，不交给模型——可复算、可测试、同一输入必然同一结果。模型只在规则边界模糊处参与：需求理解、拓扑权衡、风险解释。

**算错就报错，不给假结果。** 例如 5V→4.5V 在 85% 效率下占空比超过 1，函数直接抛异常，而不是返回一个看着正常的数字。

---

## 目录

```
poweragent/
├── poweragent/
│   ├── devparam.py         # 器件参数解析
│   ├── calc.py             # 电源参数计算与拓扑规则
│   ├── builder.py          # 工程生成 + DRC 自检
│   ├── tests/              # 58 项单元测试
├── docs/
│   ├── 立项方案.md
│   └── 技术验证报告.md
└── README.md
```
