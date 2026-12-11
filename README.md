# poweragent

输入一行电源需求，输出一个能直接改、能直接下单的嘉立创EDA 工程。

参赛话题：`#嘉立创EDA AI生态热身赛`
赛道：AI Agent 赛道

> 立项：2026-12-06 提交、2026-12-07 审核通过　仓库建立于赛事期间

---

## 现在做到哪了

**已验证的技术前提**（详见 [`docs/技术验证报告.md`](docs/技术验证报告.md)）

- 器件电气参数可获取：`lib_Device.getByLcscIds` 返回结构化的中文键值参数
- 引脚坐标可获取：`getAllPinsByPrimitiveId` 返回绝对坐标，可精确落线
- 生成流程可自动完成：单次调用 15 秒跑完建工程→放器件→连线→保存

**已实现并测试**

| 模块 | 内容 | 测试 |
|---|---|---|
| `poweragent/devparam.py` | 解析器件参数字符串，支持 `100nF` / `4.7uH` / `1.2A` 与电压范围 | 19 项 |
| `poweragent/calc.py` | Buck / Boost / LDO 参数计算与拓扑推荐规则 | 23 项 |
| `poweragent/builder.py` | 把设计规格画成 `.eprj3` 工程，含四层自检 | 45 项 |
| `poweragent/devices.py` | 器件表、按值选型、主控额定校验（含三类拓扑模板的用例） | 52 项 |
| `poweragent/circuits.py` | LDO / Buck / Boost 三类拓扑的连接模板 | 同上 |
| `poweragent/llm.py` | 模型客户端：兼容协议、多厂商预设、重试、密钥脱敏、`.env` 读取、预算与缓存 | 35 项 |
| `poweragent/nlu.py` | 需求解析：规则优先，模型兜底，字段本地校验 | 23 项 |
| `poweragent/plan.py` | 需求→拓扑→电路编排，设计说明与「自造数字」检测 | 14 项 |
| `poweragent/report.py` | Markdown 报告：数字来自代码，模型文字单列 | 7 项 |
| `poweragent/cli.py` | 命令行（`calc` / `validate` / `gen` / `ask`） | 11 项 |
| `poweragent/tests/test_sweep.py` | 工况扫描：336 组合只允许可读拒绝或成功自洽 | 4 项 |

合计 **233 项**，全绿。

**参赛材料**：[`验收表.md`](验收表.md)（25 项验收与未达项）·
[`docs/模型验证记录.md`](docs/模型验证记录.md)（厂商、模型、命令、预期结果）·
[`docs/提交填报单.md`](docs/提交填报单.md)（提交作品各字段的可粘贴文本与演示视频分镜）·
[`docs/录屏分步.md`](docs/录屏分步.md)（录屏时照着点，含 EDA 里的动作）·
[`docs/提交操作手册.md`](docs/提交操作手册.md)（从录屏到点提交的逐步操作）·
[`docs/赛事要求核对.md`](docs/赛事要求核对.md)（逐条要求与证据）·
[`SKILL.md`](SKILL.md)（作为 Agent Skill 的调用说明）

**三类拓扑端到端跑通，DRC 全部 0 违例**

| 拓扑 | 器件 | 网络 | 结果 |
|---|---|---|---|
| LDO（AMS1117-3.3） | 3 | 3 | DRC 0 违例 |
| Buck（TPS54302） | 7 | 6 | DRC 0 违例，14 条引线（4 段实线 + 10 条短桩） |
| 两级板（Buck 5 V + LDO 3.3 V，含二级 LC） | 11 | 8 | DRC 0 违例，24 条引线（4 实线 + 20 短桩），7 条图面标注 |
| Boost（MT3608 + SS34） | 8 | 5 | DRC 原始 1 条（NC 脚悬空），按设计意图过滤后 0 违例 |

主控芯片按**功能名**连接（`U1.VIN` / `U1.SW` / `U1.FB`），不按引脚号——库里的 `pinName` 本身就是功能名，换一颗引脚编号不同的同功能芯片，连接表不用改。

```bash
# 不需要客户端就能核验选型与计算
python -m poweragent calc --vin 12 --vout 3.3 --iout 2
python -m poweragent validate --topology buck --vin 12 --vout 3.3 --iout 2

# 需要客户端，生成真实工程并自检
python -m poweragent gen --topology buck --vin 12 --vout 3.3 --iout 2 --project Demo
```

**模型接入（多厂商已实测）**

经由同一个网关（阿里云百炼 MaaS，OpenAI 兼容协议）调用，同一组两个样例（模糊需求解析 + 设计说明）
两项都通过才计入。平台相同、模型厂商不同，这一点如实披露：

| 厂商 | 模型（网关 ID） | 需求解析 | 设计说明 |
|---|---|---|---|
| DeepSeek | `deepseek-v4.1-flash` | 通过 | 通过 |
| 阿里云通义千问 | `qwen4-35b-a3b` | 通过 | 通过 |
| 月之暗面 Kimi | `kimi-k3.1-pro` | 通过 | 通过 |

单家复现：`python -m poweragent ask "帮我做个从两节锂电池升到5V、1安的电源" --model kimi-k3.1-pro --explain`。
逐家的模型版本、命令与预期结果见 [`docs/模型验证记录.md`](docs/模型验证记录.md)，其中也列出了未计入的
三家（智谱推理预算不足、阶跃与 MiniMax 当前账号未开通）及原因。

**未实现**

- 多方案权衡（成本 / 效率 / 体积三选）
- 电气连通性推导（目前靠网络名隐式连通，未推导真实网表）

**已知限制（如实声明，不掩饰）**

- **PCB 器件导入**：能建出 PCB 文档，但器件导不进板。**封装本身是写进去的**——`gen` 实测 11/11 器件 `Footprint` 属性有值、`Convert to PCB` 为 `yes`（`FpChk` 干净会话复核）。卡点在导入这一步：调用 `pcb_Document.importChanges` 会阻塞到客户端 30 秒超时（HTTP 500），PCB 上仍是 0 个器件；该接口在图形会话里要等一个「导入变更」确认面板，命令行与桥接都无人可点。`pcb_Document` 只有 4 个相关方法（`importChanges` 加三个文件导入），没有可替代的静默同步接口。

- **器件表只覆盖实测确认存在的料号**：11 档电阻（10k / 13k / 20k / 24k / 31.6k / 33k / 47k /
  52.3k / 75k / 100k / 150k）、3 档电容（100nF / 4.7µF / 10µF，可并联至 60µF）、
  5 档电感（4.7 / 6.8 / 10 / 15 / 22µH），以及三类主控芯片。表外需求**直接拒绝生成**并列出可用档位
  （例如 9V→1.2V/0.1A 需约 69µH，表内最大 22µH，会报错而不是给一个感值偏小的电路）。
- 反馈分压只允许同值电阻串联（最多 3 颗），误差超过 5% 拒绝生成。
- **电感饱和电流、电容 ESR、二极管反向耐压取不到参数**，无法校验应力裕量；
  DRC 只保证连接正确，不保证器件选型满足裕量要求。
- 引脚朝向仅支持 0/180（左右引出）。实测本器件库全部引脚均为此两种；
  遇到其它朝向会在生成时报错，而不是画一条穿进器件本体的线。
- **headless 会话不会自动退出**：每次 `gen` 启动的客户端实例在生成结束后仍驻留（每个约 500 MB）。
  工程内容不受影响，但连续跑十几次会看到十几个 `lceda-pro` 进程，需要在任务管理器里手动结束。
  客户端未公开 close 接口，暂未做自动回收。
- **主控芯片的额定值会校验**（输入电压范围、输出电流上限），超范围直接拒绝生成；
  但被动件（电感饱和电流、电容 ESR、二极管耐压）取不到参数，无法校验。
- **工程名不能重复**：客户端对同名工程是静默失败（`createProject` 返回空），
  所以生成前会先检查工程目录，重名直接报错并提示换名，不会启动客户端空跑。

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

## 接入模型（可选）

核心计算与生成**不依赖模型**；模型只做两件事：把模糊需求解析成字段、写一段设计说明。
所有数字仍由 `calc` 计算，模型文字单独成节，并列出「不在计算结果中」的数字。

配置写进 `.env.local`（已 `.gitignore`，不会入库）：

```ini
LLM_API_KEY=sk-...
LLM_BASE_URL=https://<你的端点>/v1
LLM_MODEL=<模型名>
```

也可用厂商预设的环境变量，由程序自动填充端点：

| 厂商 | 环境变量 | 默认端点 / 模型 |
|---|---|---|
| DeepSeek | `DEEPSEEK_API_KEY` | `api.deepseek.com/v1` · `deepseek-chat` |
| OpenAI | `OPENAI_API_KEY` | `api.openai.com/v1` · `gpt-4o-mini` |
| Moonshot | `MOONSHOT_API_KEY` | `api.moonshot.cn/v1` · `moonshot-v1-8k` |
| 智谱 | `ZHIPU_API_KEY` | `open.bigmodel.cn/api/paas/v4` · `glm-4-flash` |
| 本地 Ollama | 无需密钥 | `localhost:11434/v1` · `qwen2.5:7b` |

### 已实测的厂商（2026-12-06，同一组两个样例）

三家均经阿里云百炼 MaaS 网关调用，OpenAI Chat Completions 协议：

| 厂商 | 模型 | 结果 |
|---|---|---|
| DeepSeek | `deepseek-v4.1-flash` | 解析 + 说明通过 |
| 阿里云通义千问 | `qwen4-35b-a3b` | 解析 + 说明通过 |
| 月之暗面 | `kimi-k3.1-pro` | 解析 + 说明通过 |

逐家复现命令与失败原因见 [`docs/模型验证记录.md`](docs/模型验证记录.md)。工程细节：

- 端点必须是 `.../compatible-mode/v1`；写成 `.../compatible-mode` 会 404（实测）
- 该模型是**推理型**：`reasoning_content` 的 token 也计入 `max_tokens`，
  预算给小了正文只剩几个字。现在 `nlu` 给 1200、说明给 2000，并识别
  `finish_reason=length` 直接报错，不把半句话当结果
- 一次「解析 + 说明」约 1000~1500 token，按国产模型定价不到 ¥0.02
- 默认超时 90 秒（推理型模型思考数十秒，30 秒会误杀）；`LLM_TIMEOUT` 可调
- 个别模型不接受 `temperature`（实测 kimi-k3），客户端会自动去掉该参数重试一次

### 额度控制（额度有限，做了四道闸）

| 机制 | 行为 |
|---|---|
| 硬上限 | 默认 ¥20，超限**直接拒绝调用**并提示走 `--no-llm`；`--budget` 或 `LLM_BUDGET_CNY` 可改 |
| 花费账本 | 每次调用记账到 `.llm_usage.json`（已 gitignore），`python -m poweragent cost` 随时查 |
| 结果缓存 | 同一请求第二次直接命中本地缓存，**不再产生费用**（实测：第二次账本金额不变） |
| 规则优先 | 能用正则解析的需求不调模型；计算与生成全程不花钱 |

实测一次性真实调用：**1156 token，¥0.0059**（按 ¥2/M 输入、¥8/M 输出这一偏高的假设估算）。
按此推算 ¥20 约可跑 **3000 次以上**；重复演示同一句话不额外计费。

```bash
python -m poweragent cost                      # 看已花与剩余
python -m poweragent ask "..." --no-llm        # 完全免费
```

```bash
# 不需要模型：规则解析
python -m poweragent ask "输入12V 输出3.3V 2A" --no-llm

# 需要模型：模糊需求 + 设计说明 + 报告
python -m poweragent ask "帮我做个从两节锂电池升到5V、1安的电源" --explain --report plan.md
```

## 一键演示（录屏用）

```bash
python demo.py            # 全流程：calc → validate → gen → 越界拒绝 → ask
python demo.py --no-gen   # 没装客户端时跳过生成段
python demo.py --no-llm   # 没配模型凭证时跳过模型段
python demo.py --wait     # 打印启动画面后等回车，再逐段执行
python demo.py --open     # 生成后用客户端打开该工程，录像里能直接看到原理图
python demo.py --auto 10  # 与 --wait 同用：倒计时后自动开始，不按回车
```

Windows 也可直接双击 `开始演示.bat`（或 `demo.bat`）：它们设好代码页与窗口尺寸，
按绝对路径找到 Python，以 `--wait --open` 启动——画面显示项目标识、处理链路与本次五段，
按回车开跑，生成完客户端窗口自动加载刚画好的工程。
每段先打印要执行的命令再原样输出结果，末尾汇总各段退出码（越界那段预期为 2）。
生成段工程名默认 `DemoVideo`，已存在时自动改用 `DemoVideo2`，不覆盖任何已有工程。

## 六个可运行案例

| # | 命令 | 预期结果 | 需要客户端 |
|---|---|---|---|
| 1 | `python -m poweragent calc --vin 12 --vout 3.3 --iout 2` | 判定为 `buck`，占空比 0.3235（含效率估算）/ 0.2750（理想）、电感 7.97 µH、饱和电流要求 ≥ 2.990 A、输出电容 4.55 µF、反馈分压 Rtop 31250 Ω | 否 |
| 2 | `python -m poweragent validate --topology buck` | `器件：7 个，网络：6 个`，`反馈分压：上臂 31600 Ω / 下臂 10000 Ω → 实际 3.33 V（目标 3.30 V，误差 1.1%）`，`校验通过` | 否 |
| 3 | `python -m poweragent gen --topology buck --vin 12 --vout 3.3 --iout 2 --project Demo` | `引线：14 条（实线 4 + 短桩 10，器件 7 个）`、`几何自检：通过`、`DRC：0 违例`，退出码 0；器件按计算结果选择（上臂 31.6k、下臂 10k、电感 10µH、输出电容 4.7µF） | 是 |
| 4 | `python -m unittest discover -s poweragent/tests` | `Ran 233 tests ... OK` | 否 |
| 5 | `python -m poweragent ask "输入12V 输出3.3V 2A" --no-llm` | 打印 `需求：输入 12V → 输出 3.3V / 2A（规则解析）`、拓扑 `buck`、`上臂 31600 Ω … 实际 3.33 V（误差 1.1%）`、电感 10µH、输出电容 4.7µF，退出码 0 | 否 |
| 6 | `python -m poweragent ask "3.7-4.2V 升压到5V 1A" --explain --report plan.md` | 额外打印一段模型生成的设计说明，并写出 `plan.md`（含第 7 节与限制声明） | 需模型凭证 |

案例 1、2、4、5 在没有装客户端的机器上也能跑完，用于核验计算逻辑、电路规格与需求解析。

非法输入会明确报错而不是给出错误结果：

```bash
python -m poweragent calc --vin 12 --vout 3.3 --iout -1
# 错误：输出电流必须为正，收到 -1.0   （退出码 2）
```

## 三种拓扑的生成结果

| 拓扑 | 主控 | 器件 | 网络 | 引线 | 四层自检 |
|---|---|---|---|---|---|
| `ldo` | AMS1117-3.3 | 3 | 3 | 8 | 规格 ✓ / 几何 ✓ / DRC 0 |
| `buck` | TPS54302 | 7 | 6 | 18 | 规格 ✓ / 几何 ✓ / DRC 0 |
| `boost` | MT3608 + SS34 | 8 | 5 | 19 | 规格 ✓ / 几何 ✓ / DRC 0（NC 脚按设计意图过滤） |

## 生成物核验（客户端里长什么样）

`gen` 不是拼字符串写文件：它启动 `lceda-pro open --headless`，用 `invoke --ext-uuid eda` 调用客户端的
`dmt_Project.createProject` / `lib_Device.search` / `sch_PrimitiveComponent.create` /
`sch_PrimitiveWire.create` / `sch_Drc.check` / `sch_Document.save`，最后由**客户端自己**写盘成
`.eprj3` 文件夹工程。生成完可以用客户端直接打开，继续改、继续跑 DRC、继续导出制造文件。

- 原理图实拍：[`docs/proof/原理图核验.html`](docs/proof/原理图核验.html) —— 用客户端导出接口
  `sch_ManufactureData.getSvgFile()` 直接产出，原始文件 `docs/proof/schematic-buck.svg`（85 KB）
- 工程位置：`%USERPROFILE%\Documents\LCEDA-Pro\projects\ProofReal`
- `.esch2` 里有 8 个 `COMPONENT`、14 条 `WIRE`、362 条 `ATTR`；14 条 `WIRE` **各挂 1 个** `NET` 属性
  （VIN 3 / SW 3 / BOOT 2 / VOUT 3 / FB 3 / GND 4），对应「短线加网络名」而不是长线互连合并

## 桥接生成：写到能导入 PCB 的程度

命令行 `invoke` 单次只有 60 秒。封装并不是障碍（`Footprint` 属性与转 PCB 标记都已写入），真正的障碍是导入接口要人在客户端里点一次确认。走官方 Bridge 可以去掉 60 秒限制：

```bash
# 先启动桥接（保持窗口打开），客户端扩展面板点重连
tools\start-bridge.bat

# 一条命令：建工程 → 写盘放器件（带封装）→ 读回 → 导入 PCB →（可选）自动布局布线
python -m poweragent pcb --topology board --vin 12 --project BoardViaBridge --route
```

| 步骤 | 用的接口 | 为什么 |
|---|---|---|
| 放器件 | `sch_SourcePrimitiveComponent.add` | 源数据接口，`properties.Footprint` 会真正写进工程 |
| 读回 | `sch_PrimitiveComponent.getAll` | 核对器件数与位号，确认写盘生效 |
| 导入 PCB | `pcb_Document.importChanges` | 封装齐了才会出现器件 |
| 布局/布线 | `startAutoLayout` / `startUltraFastAutoRouting` | 异步任务，靠 `getAutoJobStatus` 查进度 |

### 生成后直接停在 PCB 页

```bash
python -m poweragent gen --topology board --vin 12 --project MyBoard --with-pcb
# 或对已有工程：
python -m poweragent open --project MyBoard
```

这一条把「生成 → 打开客户端 → 停在 PCB 文档」连起来，输出形如：

```
已在客户端打开工程：PcbFlow4
PCB 文档：1 个（PCB3）
当前停在：PCB3　　板上器件：0 个
下一步（只需点一次）：客户端菜单「设计 → 导入变更」→ 确认，器件就落到板上。
```

四个坑都在这条命令里处理掉了：

| 现象 | 处理 |
|---|---|
| 扩展连上但窗口还停在旧工程 | 逐个窗口问 `getCurrentProjectInfo`，命中目标才继续，并把它设为活动窗口 |
| 刚建的 PCB 查列表仍是 0，于是重复建板 | 建完轮询 6 次；多余的**空板**自动收掉，有器件的板一律不碰 |
| 桥接用着用着消失 | 桥接服务加固：单请求异常不再带走进程（原先一次超时会抛 `ERR_HTTP_HEADERS_SENT` 直接退出） |
| 桥接被我这条命令的子进程回收 | 用 `DETACHED_PROCESS` 独立进程组启动，日志写 `_bridge.log` |

**导入这一步仍需点一次**：`pcb_Document.importChanges` 在图形会话里要等确认面板，接口会阻塞到 30 秒超时（见上文）。命令的作用是把人和那一下点击放到同一屏。

`poweragent/bridge.py` 自动在 49620–49629 找服务，并区分「Bridge 没起」与「客户端没连上」两种失败。

### 写盘接口 `add` 的四个必填参数（文档没写全，逐个试出来的）

| 参数 | 缺了会怎样 |
|---|---|
| `projectId` | `PARAM_REQUIRED: 缺少必填参数 projectId` |
| `schematicName` | `PARAM_REQUIRED: schematicName 必填` |
| `pageName` | `PARAM_REQUIRED: pageName 必填` |
| ~~`properties.Footprint`~~ | `PARAM_INVALID: Footprint 由内部维护，不允许通过 properties 修改` |

封装由 `create()` 的第 4 个参数带入库内 `footprintName`，落在器件的「Footprint」属性上；`.esch2` 里还有一层 `attrs.Footprints` 恒为 `[]`，那是另一套标记、与 PCB 导入无关——早期把它当根因是误判，已按实测更正。

**已知硬限制**：`schematicName` 走全局唯一校验，而系统给每个工程的原理图都分配 `Schematic1`。
多工程环境下 `getAllSchematicsInfo()` 会返回多个同名项，`add` 直接拒：`INTERNAL_ERROR: 原理图名称不唯一`。
要跑通写盘路径，需要工作区里只有一个工程，或先把其他工程的同名原理图改名。

## 制造资料：从原理图到能交给板厂

原理图只是设计的一半，板厂要的是 BOM、工艺声明和封存清单。`fab` 不连客户端，直接从同一份电路规格产出：

```bash
python -m poweragent fab --topology board --vin 12 --project PowerBoard --out fab_out \
  --layers 2 --thickness 1.6 --copper-oz 1 --qty 10 \
  --line-width 0.15 --line-spacing 0.15 --hole-diameter 0.3
```

产出三份：

| 文件 | 内容 |
|---|---|
| `bom.csv` | 位号聚合、器件名、封装、数量；取不到封装的标「待核对」，不编造 |
| `mfg-note.md` | 叠层/板厚/铜厚/阻焊/表面处理/数量 + BOM 摘要 + 规则核对表 + 待确认项 |
| `release.json` | 每个文件的 sha256 与字节数，用于事后核对交付物没被替换 |

工艺规则按三档判定：低于极限 `FAIL`、达极限未达建议 `WARN`、达到建议 `PASS`；**没声明的一律 `BLOCKED`**，不替用户填默认值——这条来自「缺证据不得通过」的原则。

## 生成为什么分两段执行

客户端的 `invoke` 单次预算是 **60 秒**，超时结果直接丢弃（返回 `REQUEST_TIMEOUT`）。
整段脚本（建工程 + 放 11 个器件 + 20 条连线 + DRC + 图面标注）会撞上这条线，
所以拆成两段在同一个 headless 会话里连续执行：

1. 建工程 → 建板 → 建原理图页 → 打开图页（约 10 秒）
2. 放器件 → 连线 → 保存 → 几何自检 → DRC → 标注（约 40 秒）

`--with-pcb` 再追加第三段做 PCB 同步。另外 `--code` 必须用进程参数直传，
经 shell 的 `$(cat 文件)` 传 10 KB 脚本会让 `createProject` 静默返回 undefined。

## 开关频率怎么定的

选型不取默认值。`calc --sweep` 会把 300 k–1000 k 五档全算一遍，逐档给出电感需求与最近的标准档：

```
    fsw |      L需求 |      选用 |   Isat |    Cout | 电感料号
  300k |  16.20uH |  22.0uH |  2.99A |  10.0uF | SWPA6045S220MT
  500k |   9.72uH |  10.0uH |  2.99A |   4.7uF | SWPA6045S100MT
 1000k |   4.86uH |   6.8uH |  2.99A |   4.7uF | SWPA6045S6R8MT
```

结论：500 kHz 处需求 9.72 µH 正好落在 10 µH 标准档；再往上频率省下的电感体积，
换来的是开关损耗与 EMI。程序按这个结论选型，`sweep_buck()` 有 5 项单测锁住趋势。

## 设计原则

**规则先行，模型兜底。** 占空比、电感量、反馈电阻这类有闭式解的，一律用公式算，不交给模型——可复算、可测试、同一输入必然同一结果。模型只在规则边界模糊处参与：需求理解、拓扑权衡、风险解释。

**算错就报错，不给假结果。** 例如 5V→4.5V 在 85% 效率下占空比超过 1，函数直接抛异常，而不是返回一个看着正常的数字；
器件表里没有合适档位时同样拒绝生成，不静默降级到最接近的实物。

**器件必须在额定范围内。** 器件表里的实测参数（如 `输入电压:4.5V~28V;输出电流(最大值):3A`）
会参与校验：30V 输入 12V 芯片、4A 输出 3A 芯片都会直接报错，而不是生成一份「DRC 0 违例」的超规格电路。

**选型必须由计算驱动。** 每个电阻、电容、电感的值都来自 `calc` 的结果再经 `devices` 选型，
生成后 CLI 会打印「目标电压 vs 实际分压后的电压」，供现场核对。上臂多颗电阻必须首尾**串联**，
中间节点单独建网络——都接在 VOUT 与 FB 之间就是并联，实际阻值只剩 1/n。

**两种占空比口径分开给。** `duty` 是含效率估算的实际占空比（0.3235），`duty_ideal` 是理想占空比（0.2750）。
电感量必须用理想占空比推导，否则会把损耗重复计入、高估电感约 1/η 倍。

---

## 目录

```
poweragent/
├── poweragent/
│   ├── devparam.py         # 器件参数解析（含量程解析）
│   ├── calc.py             # 电源参数计算与拓扑规则
│   ├── devices.py          # 器件表、按值选型、额定校验
│   ├── circuits.py         # LDO / Buck / Boost 连接模板
│   ├── builder.py          # 工程生成 + 四层自检
│   ├── llm.py              # 模型客户端（OpenAI 兼容）
│   ├── nlu.py              # 需求解析（规则优先，模型兜底）
│   ├── plan.py             # 编排与设计说明
│   ├── report.py           # Markdown 报告
│   ├── cli.py              # 命令行入口
│   └── tests/              # 233 项单元测试
├── docs/
│   ├── 立项方案.md
│   ├── 报名填报单.md      # 报名阶段存档
│   ├── 提交填报单.md      # 提交阶段：字段文本 + 视频分镜
│   ├── 提交操作手册.md    # 从录屏到点提交的逐步操作
│   ├── 模型验证记录.md    # 厂商/模型/命令/预期结果（赛事要求）
│   ├── 技术验证报告.md
│   └── 示例报告.md
├── .env.local              # 模型凭证（已 gitignore，不入库）
├── SKILL.md                # Agent Skill 描述（何时调用、能力边界）
├── demo.py                 # 一键演示（录屏用）
├── demo.bat                # Windows 双击版：调用 demo.py --wait
├── 验收表.md              # 25 项验收 + 未达项
├── LICENSE
└── README.md
```

## 许可

MIT，见 [`LICENSE`](LICENSE)。
