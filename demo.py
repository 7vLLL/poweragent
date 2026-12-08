#!/usr/bin/env python
"""一键演示：按录屏分镜顺序跑完 calc / validate / gen / ask。

用法：
    python demo.py              # 全流程（含真实生成，需要已安装嘉立创EDA 专业版）
    python demo.py --no-gen     # 跳过生成段（没装客户端时用）
    python demo.py --no-llm     # 跳过模型段（没配凭证时用）
    python demo.py --fast       # 段间停顿缩短到 0.4 秒

设计说明：
- 只调用 `python -m poweragent`，不复制任何计算逻辑，避免演示结果与真实命令不一致；
- 每段先打印将要执行的命令，再原样输出结果，录屏时观众能看清输入；
- 某段失败不中断后续，末尾给出各段退出码汇总；「越界需求」一段本来就该返回 2，不计为失败；
- 生成段会写一个工程到客户端 projects 目录，脚本不删除任何已有工程。
"""
from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
PAUSE = 1.2


def projects_dir() -> str:
    """与 poweragent/builder.py 保持一致：客户端工程默认根目录。"""
    return os.path.join(os.path.expanduser("~"), "Documents", "LCEDA-Pro", "projects")


def rule(title: str) -> None:
    print()
    print("=" * 66)
    print(f"  {title}")
    print("=" * 66)
    sys.stdout.flush()


def say(text: str) -> None:
    print(f"\n> {text}")
    sys.stdout.flush()
    time.sleep(PAUSE)


def wait_enter(prompt: str) -> None:
    try:
        input(prompt)
    except EOFError:
        pass


def show_guide() -> None:
    """启动画面：项目标识、处理链路、本次将执行的五段。"""
    print()
    print("=" * 72)
    print("  poweragent  v0.1.0    power-supply design agent")
    print("  #嘉立创EDA AI生态热身赛 · AI Agent 赛道")
    print("=" * 72)
    print("  pipeline   requirement -> topology -> params -> bom -> .eprj3 -> sch_drc")
    print("  policy     rules first, model as fallback, every number recomputable")
    print("  backend    lceda-pro CLI  (dmt_Project / sch_PrimitiveWire / sch_Drc)")
    print(f"  runtime    Python {platform.python_version()}  |  target JLCEDA Pro 4.1.78")
    print("-" * 72)
    print("  [1] calc       参数计算    12 V -> 3.3 V / 2 A，占空比 / 电感 / 分压")
    print("  [2] validate   规格校验    器件 7 · 网络 6 · 分压回算误差 1.1%")
    print("  [3] gen        工程生成    Buck，18 条引线，四层自检，DRC 0 违例")
    print("  [4] gen        负例        30 V / 4 A 超出主控额定，拒绝生成")
    print("  [5] ask        模型链路    模糊需求解析 + 设计说明（规则判不出才调用）")
    print("-" * 72)
    print("  生成段结束后自动调客户端打开该工程，可在软件里查看原理图与 DRC")
    print()


def run(args: list[str], expect: int = 0) -> int:
    rule("python -m poweragent " + " ".join(args))
    code = subprocess.call([sys.executable, "-m", "poweragent", *args], cwd=ROOT)
    mark = "符合预期" if code == expect else f"与预期不符（预期 {expect}）"
    print(f"\n[退出码 {code} · {mark}]")
    sys.stdout.flush()
    time.sleep(PAUSE)
    return code


def main() -> int:
    global PAUSE
    p = argparse.ArgumentParser(description="poweragent 一键演示")
    p.add_argument("--no-gen", action="store_true", help="跳过生成段")
    p.add_argument("--no-llm", action="store_true", help="跳过模型段")
    p.add_argument("--fast", action="store_true", help="段间停顿 0.4 秒")
    p.add_argument("--wait", action="store_true", help="开始前与结束后各等一次回车（录屏用）")
    p.add_argument("--auto", type=int, default=0, metavar="秒",
                   help="与 --wait 同用：显示倒计时后自动开始，不需要按键")
    p.add_argument("--open", action="store_true",
                   help="生成后用嘉立创EDA 客户端打开该工程（录屏时要拍到软件画面）")
    a = p.parse_args()
    if a.fast:
        PAUSE = 0.4

    if a.wait:
        show_guide()
        if a.auto > 0:
            print(f"  倒计时 {a.auto} 秒后自动开始 …\n")
            for i in range(a.auto, 0, -1):
                print(f"    剩余 {i:>2} 秒", end="\r", flush=True)
                time.sleep(1)
            print(" " * 24, end="\r")
        else:
            wait_enter("  按回车执行 > ")

    codes: list[tuple[str, int, int]] = []

    say("一句话需求 → 一个能直接改、能直接 DRC 的嘉立创EDA 工程。先算参数。")
    codes.append(("calc", run(["calc", "--vin", "12", "--vout", "3.3", "--iout", "2"]), 0))

    say("同一组规格，先校器件与网络：分压实算 3.33V，误差 1.1%。")
    codes.append(
        ("validate", run(["validate", "--topology", "buck", "--vin", "12", "--vout", "3.3", "--iout", "2"]), 0)
    )

    if not a.no_gen:
        name = "DemoVideo"
        seq = 2
        while os.path.isdir(os.path.join(projects_dir(), name)):
            name = f"DemoVideo{seq}"
            seq += 1
        if name != "DemoVideo":
            print(f"\n提示：客户端里已有 DemoVideo（可能还开着历史工程），本次改用 {name}")
        say(f"核心一步：真的画进 .eprj3，建工程 → 放器件 → 连线 → 保存 → DRC。工程名 {name}。")
        print('  -> eda.dmt_Project.createProject("%s")' % name)
        print('  -> eda.lib_Device.search("TPS54302DDCR_C316459")')
        print("  -> eda.sch_PrimitiveComponent.create(...)   x 7")
        print("  -> eda.sch_PrimitiveWire.create(...)        x 18")
        print("  -> eda.sch_Drc.check(true, false, true)")
        print("  -> eda.sch_Document.save()")
        print()
        sys.stdout.flush()
        time.sleep(PAUSE)
        gen_code = run(["gen", "--topology", "buck", "--vin", "12", "--vout", "3.3", "--iout", "2", "--project", name])
        if gen_code != 0:
            retry = name + "R"
            print(f"\n  !! 第三段失败（退出码 {gen_code}），改用 {retry} 自动重试一次 …\n")
            time.sleep(3)
            name = retry
            gen_code = run(["gen", "--topology", "buck", "--vin", "12", "--vout", "3.3", "--iout", "2", "--project", retry])
        if gen_code != 0:
            print("\n  !! 两次都没成功，本次不打开客户端。常见原因是客户端正忙或实例过多；")
            print("     结束掉多余的 lceda-pro 进程后重新双击脚本即可。\n")
        codes.append(("gen", gen_code, 0))

        if a.open and gen_code == 0:
            ep = os.path.join(projects_dir(), name, name + ".eprj3")
            if os.path.exists(ep):
                say(f"用嘉立创EDA 客户端打开 {name}.eprj3 —— 接下来画面里应该出现原理图。")
                try:
                    subprocess.Popen(
                        ["lceda-pro", "open", "--path", ep],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                except FileNotFoundError:
                    print("  未找到 lceda-pro，跳过自动打开；工程仍在 " + os.path.dirname(ep))
                    time.sleep(PAUSE)
                else:
                    time.sleep(14)
                time.sleep(2)
                print("\n  提示：把客户端窗口拖到屏幕右半边、终端放左半边，")
                print("  这样镜头里既有命令输出，也有软件里的原理图。\n")
                time.sleep(PAUSE)

        say("反例：30V 输入 4A 输出超出这颗芯片额定，程序直接拒绝，不给超规格电路。")
        codes.append(
            (
                "gen-越界",
                run(
                    ["gen", "--topology", "buck", "--vin", "30", "--vout", "3.3", "--iout", "4", "--project", "BadCase"],
                    expect=2,
                ),
                2,
            )
        )

    if not a.no_llm:
        say("模糊需求才交给模型：规则判不出输入电压，模型解析并打印自己的假设。")
        codes.append(
            (
                "ask",
                run(["ask", "帮我做个从两节锂电池升到5V、1安的电源", "--explain"]),
                0,
            )
        )

    rule("各段退出码")
    bad = 0
    for label, got, want in codes:
        ok = "OK" if got == want else "NG"
        if got != want:
            bad += 1
        print(f"  {label:<10} 退出码 {got}（预期 {want}） {ok}")
    print()
    print("  repo    https://github.com/7vLLL/poweragent")
    print("  tests   python -m unittest discover -s poweragent/tests   # 233 项")
    print("  docs    docs/提交填报单.md · docs/模型验证记录.md · 验收表.md")
    print("  output  %USERPROFILE%\\Documents\\LCEDA-Pro\\projects")

    if a.wait:
        print()
        wait_enter("  按回车关闭窗口 > ")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
