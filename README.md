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
| `poweragent/builder.py` | 把设计规格画成 `.eprj3` 工程，含四层自检 | 32 项 |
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
- 器件值按计算结果选取（如 Buck 输出电容算得 4.55 µF → 选 4.7 µF，Boost 需 14.8 µF → 两颗 10 µF 并联），
  但**电感饱和电流、电容 ESR、二极管反向耐压取不到参数**，无法校验应力裕量；DRC 只保证连接正确，
  不保证器件选型满足裕量要求

---

## 安装

无第三方依赖，Python 3.10+。

```bash
git clone https://github.com/7vLLL/poweragent.git
cd poweragent
```

可选装成命令（需要环境内有 setuptools）：

```bash
pip install -e .
poweragent --help
```

不装也能直接用 `python -m poweragent`，功能一致。

生成真实工程需要本机已安装嘉立创EDA 专业版及其 CLI（`lceda-pro`）；**参数计算与校验不需要客户端**。

## 四个可运行案例

| # | 命令 | 预期结果 | 需要客户端 |
|---|---|---|---|
| 1 | `python -m poweragent calc --vin 12 --vout 3.3 --iout 2` | 判定为 `buck`，占空比 0.3235、电感 9.38 µH、饱和电流要求 ≥ 2.990 A、输出电容 4.55 µF、反馈分压 Rtop 31250 Ω | 否 |
| 2 | `python -m poweragent validate --topology buck` | `器件：7 个，网络：6 个`，`校验通过` | 否 |
| 3 | `python -m poweragent gen --topology buck --vin 12 --vout 3.3 --iout 2 --project Demo` | `引线：18 条`、`几何自检：通过`、`DRC：0 违例`，退出码 0；器件按计算结果选择（上臂 31.6k、下臂 10k、电感 10µH、输出电容 4.7µF） | 是 |
| 4 | `python -m unittest discover -s poweragent/tests` | `Ran 87 tests ... OK` | 否 |

案例 1、2、4 在没有装客户端的机器上也能跑完，用于核验计算逻辑与电路规格。

非法输入会明确报错而不是给出错误结果：

```bash
python -m poweragent calc --vin 12 --vout 3.3 --iout -1
# 错误：输出电流必须为正，收到 -1.0   （退出码 2）
```

## 三种拓扑的生成结果

| 拓扑 | 主控 | 器件 | 网络 | 引线 | 三层自检 |
|---|---|---|---|---|---|
| `ldo` | AMS1117-3.3 | 3 | 3 | 8 | 规格 ✓ / 几何 ✓ / DRC 0 |
| `buck` | TPS54302 | 7 | 6 | 18 | 规格 ✓ / 几何 ✓ / DRC 0 |
| `boost` | MT3608 + SS34 | 8 | 5 | 19 | 规格 ✓ / 几何 ✓ / DRC 0（NC 脚按设计意图过滤） |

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
