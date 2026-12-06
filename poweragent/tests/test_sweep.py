"""工况扫描：大批输入组合下不允许出现非 ValueError 的异常。

前几轮的缺陷大多集中在边界输入（0、负数、超范围）与「表内没有合适档位」，
逐个手写用例容易漏。这里用网格把三类拓扑都扫一遍，只允许两种结果：

1. 抛出 ValueError（可读的拒绝）；
2. 成功生成，且 spec 能通过自检、facts 与实际放置的物料一致。

出现 ZeroDivisionError / KeyError / TypeError 一律视为缺陷——那意味着
用户会看到异常栈而不是一句能读懂的话。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.circuits import boost_5v, buck_adj, ldo_3v3  # noqa: E402
from poweragent.devices import DEVICES  # noqa: E402

VINS = (2.0, 3.3, 3.7, 5.0, 9.0, 12.0, 24.0)
VOUTS = (1.2, 1.8, 2.5, 3.3, 5.0, 9.0, 12.0, 15.0)
IOUTS = (0.1, 0.5, 1.0, 2.0, 3.0, 4.0)
VALUE = {d.device: d.value for d in DEVICES.values() if d.value}


class TestOperatingPointSweep(unittest.TestCase):
    def _exercise(self, builder, vin, vout, iout):
        try:
            spec = builder(vin=vin, vout=vout, iout=iout)
        except ValueError:
            return None                     # 明确拒绝，属正常结果
        except Exception as exc:            # noqa: BLE001 - 就是要把非预期异常抓出来
            self.fail(f"{builder.__name__}(vin={vin}, vout={vout}, iout={iout}) "
                      f"抛出了非预期异常 {type(exc).__name__}: {exc}")
        # 成功生成时必须内部自洽
        self.assertEqual(spec.validate(), [],
                         f"{builder.__name__}({vin},{vout},{iout}) 生成的规格未通过自检")
        if spec.facts and spec.facts.fb_top:
            rs = [p for p in spec.parts if p.des.startswith("R")]
            *tops, bottom = rs
            top = sum(VALUE[r.device] for r in tops)
            bot = VALUE[bottom.device]
            self.assertAlmostEqual(spec.facts.fb_top, top, places=6)
            self.assertAlmostEqual(spec.facts.fb_bottom, bot, places=6)
            self.assertLess(abs(spec.facts.actual_vout / spec.facts.target_vout - 1), 0.05,
                            f"{builder.__name__}({vin},{vout},{iout}) 实际输出电压偏差超过 5%")
        return spec

    def test_buck_grid(self):
        for vin in VINS:
            for vout in VOUTS:
                for iout in IOUTS:
                    self._exercise(buck_adj, vin, vout, iout)

    def test_boost_grid(self):
        for vin in VINS:
            for vout in VOUTS:
                for iout in IOUTS:
                    self._exercise(boost_5v, vin, vout, iout)

    def test_ldo_grid(self):
        for vin in VINS:
            for vout in VOUTS:
                for iout in IOUTS:
                    self._exercise(ldo_3v3, vin, vout, iout)

    def test_sweep_produces_both_outcomes(self):
        """自检用的网格必须真的同时覆盖「拒绝」与「成功」，否则等于没扫。"""
        ok = rejected = 0
        for vin in VINS:
            for vout in VOUTS:
                for iout in IOUTS:
                    try:
                        buck_adj(vin=vin, vout=vout, iout=iout)
                        ok += 1
                    except ValueError:
                        rejected += 1
        self.assertGreater(ok, 20, "成功样本过少，网格未覆盖有效工况")
        self.assertGreater(rejected, 20, "拒绝样本过少，网格未覆盖非法工况")


if __name__ == "__main__":
    unittest.main(verbosity=2)
