
"""指标：与只读参照的倍数、三档规模吞吐、峰值内存、工作缓冲分配次数。"""
import time
import tracemalloc

import cases
import core
import oracle_bin


def main():
    data, entries = cases.get("gate")
    parts = cases.split(data, "fixed", k=6)
    t0 = time.perf_counter()
    oracle_bin.baseline([bytes(p) for p in parts])
    tb = time.perf_counter() - t0
    t0 = time.perf_counter()
    got = core.parse(parts)
    tm = time.perf_counter() - t0
    print("gate bytes=%d nums=%d base_ms=%.3f impl_ms=%.3f speedup=%.1f"
          % (len(data), got["n"], tb * 1e3, tm * 1e3, tb / tm if tm > 0 else 0.0))
    rates = {}
    for case in ("k4", "mid", "med", "bulk"):
        data, entries = cases.get(case)
        best = 0.0
        for _ in range(2):
            t0 = time.perf_counter()
            core.parse((data,))
            dt = time.perf_counter() - t0
            if dt <= 0.0:
                dt = 1e-9
            rate = len(entries) / dt
            if rate > best:
                best = rate
        rates[case] = best
        st = core.stats()
        print("case=%s bytes=%d nums=%d nums_per_s=%.0f staging=%d alloc=%d"
              % (case, len(data), len(entries), best, st["staging"], st["alloc"]))
    data, entries = cases.get("bulk")
    tracemalloc.start()
    tracemalloc.reset_peak()
    core.parse((data,))
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print("bulk peak_bytes=%d" % peak)
    core.reset_stats()
    core.parse((cases.get("k4")[0],))
    core.reset_stats()
    for _ in range(1000):
        core.parse((cases.get("k4")[0],))
    print("k4 1000_calls_alloc=%d" % int(core.stats().get("alloc", 0)))
    if rates["k4"] > 0.0:
        print("scale_drop=%.2f%% (4KB -> 60KB)"
              % ((1.0 - rates["mid"] / rates["k4"]) * 100.0))
    print("done")
