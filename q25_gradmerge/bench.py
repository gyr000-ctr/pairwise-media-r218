
"""指标：与只读参照的倍数、四档规模吞吐、峰值分配、工作缓冲分配次数。"""
import time
import tracemalloc

import cases
import core
import oracle_bin


def main():
    sh, L = cases.get("gate")
    t0 = time.perf_counter()
    oracle_bin.baseline(sh)
    tb = time.perf_counter() - t0
    t0 = time.perf_counter()
    got = core.merge(sh)
    tm = time.perf_counter() - t0
    ops = len(sh) * L
    print("gate shards=%d elems=%d base_ms=%.3f impl_ms=%.3f speedup=%.1f"
          % (len(sh), ops, tb * 1e3, tm * 1e3, tb / tm if tm > 0 else 0.0))
    rates = {}
    for case in ("k4", "mid", "bulk"):
        sh, L = cases.get(case)
        best = 0.0
        for _ in range(3):
            t0 = time.perf_counter()
            core.merge(sh)
            dt = time.perf_counter() - t0
            if dt <= 0.0:
                dt = 1e-9
            rate = (len(sh) * L) / dt
            if rate > best:
                best = rate
        rates[case] = best
        print("case=%s shards=%d elems=%d elems_per_s=%.0f"
              % (case, len(sh), len(sh) * L, best))
    sh, L = cases.get("mid")
    tracemalloc.start()
    tracemalloc.reset_peak()
    core.merge(sh)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print("mid peak_bytes=%d" % peak)
    core.reset_stats()
    core.merge(sh)
    core.reset_stats()
    for _ in range(1000):
        core.merge(sh)
    print("mid 1000_calls_alloc=%d" % int(core.stats().get("alloc", 0)))
    if rates["k4"] > 0.0:
        print("scale_drop=%.2f%% (4KB -> 40KB)"
              % ((1.0 - rates["mid"] / rates["k4"]) * 100.0))
    print("done")
