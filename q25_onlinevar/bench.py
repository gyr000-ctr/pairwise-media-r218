
"""指标：与只读参照的倍数、四档规模吞吐、峰值分配、窗口缓冲分配次数。"""
import time
import tracemalloc

import cases
import core
import oracle_bin


def main():
    seg, window = cases.get("gate")
    t0 = time.perf_counter()
    oracle_bin.baseline(seg, window)
    tb = time.perf_counter() - t0
    t0 = time.perf_counter()
    got = core.apply(seg, window)
    tm = time.perf_counter() - t0
    samples = sum(len(s) for s in seg)
    print("gate samples=%d window=%d base_ms=%.3f impl_ms=%.3f speedup=%.1f"
          % (samples, window, tb * 1e3, tm * 1e3, tb / tm if tm > 0 else 0.0))
    rates = {}
    for case in ("k4", "mid", "bulk"):
        seg, window = cases.get(case)
        total = sum(len(s) for s in seg)
        best = 0.0
        for _ in range(3):
            t0 = time.perf_counter()
            core.apply(seg, window)
            dt = time.perf_counter() - t0
            if dt <= 0.0:
                dt = 1e-9
            rate = total / dt
            if rate > best:
                best = rate
        rates[case] = best
        print("case=%s samples=%d window=%d samples_per_s=%.0f"
              % (case, total, window, best))
    seg, window = cases.get("mid")
    tracemalloc.start()
    tracemalloc.reset_peak()
    core.apply(seg, window)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print("mid peak_bytes=%d" % peak)
    core.reset_stats()
    core.apply(seg, window)
    core.reset_stats()
    for _ in range(500):
        core.apply(seg, window)
    print("mid 500_calls_alloc=%d" % int(core.stats().get("alloc", 0)))
    if rates["k4"] > 0.0:
        print("scale_drop=%.2f%% (4KB -> 40KB)"
              % ((1.0 - rates["mid"] / rates["k4"]) * 100.0))
    print("done")
