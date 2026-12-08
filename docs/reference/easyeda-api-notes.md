# 嘉立创EDA 扩展 API 关键条目摘录

本项目通过 `lceda-pro invoke --ext-uuid eda` 直接调用客户端扩展 API。
以下条目摘自官方文档，标注了每条对应的实测结论。

## 官方文档

- API 参考：<https://prodocs.lceda.cn/cn/api/reference/>
- 器件图元类：<https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_primitivecomponent.html>
- 创建器件：<https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_primitivecomponent.create.html>
- 开发 SDK（含示例）：<https://github.com/easyeda/easyeda-api-sdk>
- 官方 AI 辅助 skill：<https://github.com/easyeda/easyeda-api-skill>

## 一、create() 的签名（8 个参数）

```
create(component, x, y, subPartName, rotation, mirror, addIntoBom, addIntoPcb)
  component    关联库器件（可带 symbol / symbolName 指定具体符号）
  x, y         器件锚点坐标（不是外形中心）
  subPartName  子部件名称（多子部件器件才需要）
  rotation     旋转角，必须填真实值
  mirror       是否镜像
  addIntoBom   是否加入 BOM
  addIntoPcb   是否转到 PCB          ← PCB 导入的关键开关
```

本项目用法（`poweragent/builder.py`）：

```js
create(hit, p.x, p.y, undefined, p.rot, false, true, true)
//                                         ↑BOM  ↑转 PCB
```

## 二、一条容易漏掉的备注（本项目 PCB 卡点的根因之一）

> **cli** - 画布图元创建需前端已打开对应图页；**写盘场景请改用 add**

即：`sch_PrimitiveComponent.create` 属于「画布」API，在 headless / 写盘场景下
即使器件落进了 `.esch2`，`addIntoBom` / `addIntoPcb` 这类标记也未必落到工程数据里。
写盘场景应改用 `sch_SourcePrimitiveComponent.add`。

## 三、其它两条影响连线的备注

> - 引脚坐标可能不在布线栅格上（如出现 `698.5` 半格值），连接导线时两端须使用**原始坐标**，
>   四舍五入会使端点散落为大量 `$xNnn` 短线；
> - `x` / `y` 是器件锚点，不是外形中心。

本项目已按第一条处理：引脚坐标全部取自 `getAllPinsByPrimitiveId`，不做取整。

## 四、PCB 侧可用能力（实测已确认存在）

| 接口 | 用途 | 实测结果 |
|---|---|---|
| `dmt_Pcb.createPcb` | 建 PCB 文档 | 返回成功，工程内出现 PCB1..PCBn |
| `pcb_Document.importChanges` | 原理图变更导入 PCB | 返回 `true`，但器件数 0 |
| `sch_Document.importChanges` | 原理图侧推送变更 | 未能在 headless 会话取到上下文 |
| `pcb_Document.autoLayout` / `startAutoLayout` | 自动布局 | 未验证 |
| `pcb_Document.startUltraFastAutoRouting` | 自动布线 | 未验证 |
| `pcb_Document.getRatlines` | 取飞线 | 未验证（板为空） |

## 五、文字标注（已验证可用）

```
sch_PrimitiveText.create(x, y, 文本, rotation)
```

实测：第 5 个参数会让调用返回空，字号只能用客户端默认值；
`fontSize` 在 `.esch2` 里为 `null`，由客户端按默认字号渲染。

## 六、其它实测坑

- `lib_Device.search` 的冷启动需要等库列表初始化，太快调用报
  「库列表尚未初始化完成」，等待约 3 秒即可。
- headless 打开**已存在**的工程（`open --path xxx.eprj3`）后，
  `getAllSchematicPagesInfo()` 返回空、文档上下文不可用；
  只有「本次会话内创建的工程」才能继续操作图页。

## 七、写盘专用接口 add（PCB 打通的下一步）

官方文档明确区分两条放置路径：

| 接口 | 定位 | 前提 |
|---|---|---|
| `sch_PrimitiveComponent.create` | 画布 API | 前端已打开对应图页；`addIntoBom` / `addIntoPcb` 标记在 headless 下不落工程数据 |
| `sch_SourcePrimitiveComponent.add` | **源数据 API** | 直接写工程源数据，不需要打开图页 |

`add` 的签名与选项（EDA v4.1.83 起提供，本机 4.1.78 已能访问到该方法名）：

```ts
add(options: ISCH_SourcePrimitiveComponentAddOptions)
  -> Promise<{ ok, value?: { primitiveId, designator }, error?: { code } }>

options = {
  libraryUuid: string      // 器件所属库 UUID（取自 lib_Device.search 结果）
  name: string             // 器件名，库内唯一
  x: number, y: number     // 器件锚点，不是外形中心
  rotation?: number        // 缺省 0
  mirror?: boolean
  subPartName?: string     // 多 Part 器件才需要
  designator?: string      // 省略则内部按规则分配
  properties?: { [k: string]: string }   // 业务属性键值表，整表覆盖式写入
}
```

三条要注意：

1. **properties 是整表覆盖**，要把位号、值、封装等一起写，不能只写一项；
2. 写入**异步生效**，返回 ok 只代表写进 Source，网表 / DRC 约 1 秒后才刷新，
   紧接着读到的旧快照不能当成失败；
3. 引脚坐标要用 `sch_SourcePin.getGeometry()` 取（`sch_PrimitiveComponent.getAllPinsByPrimitiveId`
   属画布 API，Source 路径下拿不到）。

配套的 Source 侧接口（同一命名空间下已确认存在）：
`add`、`addFromLibraryFile`、`addNetFlag`、`update`、`updateAttribute`、`replace`、`remove`、`get`。

其中 `addNetFlag` 能放电源/地符号——这正是当前原理图缺的 GND 符号。
