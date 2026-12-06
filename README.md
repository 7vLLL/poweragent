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
| `poweragent/builder.py` | 把设计规格画成 `.eprj3` 工程，并跑 DRC 自检 | 15 项 |

**端到端已跑通**：LDO 电路（AMS1117-3.3 + 两颗 100nF）——3 器件、7 条引线、3 个网络，17 秒生成，**DRC 0 违例**。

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

- 器件参数表（本地维护的 C 编号 → 参数）与自动选型
- 模型接入（需 API key）
- 多方案权衡与设计报告
- Buck / Boost 的完整电路生成（目前只验证了 LDO）

---

## 运行

无第三方依赖，Python 3.10+。

```bash
# 全部测试（应为 45 项通过）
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
│   └── tests/              # 45 项单元测试
├── docs/
│   ├── 立项方案.md
│   └── 技术验证报告.md
└── README.md
```
