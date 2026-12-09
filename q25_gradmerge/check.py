
"""公开验收：形状 / 变体 / 规模 / 畸形 / 数值五张矩阵 + 两条参照 + 速率/内存/分配。"""
import array
import gc
import math
import sys
import threading
import time
import tracemalloc
from fractions import Fraction

import cases
import core
import oracle_bin

COMMON_GUARD = 1

REL = 1e-12
PEAK_MAX = 4096
SPEEDUP = 20.0
DEGRADE = 0.10
ALLOC_ROUNDS = 1000
WS = b" \t\r\n"


def fail(msg):
    print("FAIL " + msg)
    sys.exit(1)


def best_rate(fn, ops, rounds=3):
    best = 0.0
    gc.collect()
    gc.disable()
    try:
        for _ in range(rounds):
            t0 = time.perf_counter()
            fn()
            dt = time.perf_counter() - t0
            if dt <= 0.0:
                dt = 1e-9
            rate = ops / dt
            if rate > best:
                best = rate
    finally:
        gc.enable()
    return best


def interleaved(items, rounds=5, warmup=1):
    """items: [(tag, fn, ops, reps)]；每轮里每项重复 reps 次取最小单次用时，
    各轮交替进行，避免“跑得久的尺寸更容易撞上抖动”的偏置；首轮只做预热。"""
    best = {}
    for tag, _fn, _ops, _reps in items:
        best[tag] = 1e9
    gc.collect()
    gc.disable()
    try:
        for r in range(rounds + warmup):
            for tag, fn, ops, reps in items:
                local = 1e9
                for _r in range(reps):
                    t0 = time.perf_counter()
                    fn()
                    dt = time.perf_counter() - t0
                    if dt <= 0.0:
                        dt = 1e-9
                    if dt < local:
                        local = dt
                if r < warmup:
                    continue
                per = local / ops
                if per < best[tag]:
                    best[tag] = per
    finally:
        gc.enable()
    return {tag: 1.0 / per for tag, per in best.items()}


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def gate_speed(mine, base, tag):
    if mine < SPEEDUP * base:
        fail("%s 吞吐 %.0f 不足基准 %.0f 的 %.0f 倍（实测 %.1f 倍）"
             % (tag, mine, base, SPEEDUP, mine / base if base > 0 else 0.0))


def gate_degrade(small, big, tag):
    if small <= 0.0:
        fail("%s 小规模吞吐为 0" % tag)
    if big < (1.0 - DEGRADE) * small:
        fail("%s 规模放大 10 倍后吞吐 %.0f -> %.0f，降幅 %.1f%% 超过 %.0f%%"
             % (tag, small, big, (1.0 - big / small) * 100.0, DEGRADE * 100.0))


def gate_alloc(core, part, tag):
    core.parse(part) if hasattr(core, "parse") else None
    core.reset_stats()
    for _ in range(ALLOC_ROUNDS):
        core.parse(part)
    left = int(core.stats().get("alloc", 0))
    if left > 0:
        fail("%s 在 %d 次调用里新分配工作缓冲 %d 次" % (tag, ALLOC_ROUNDS, left))


def expect_code(fn, code, tag):
    try:
        fn()
    except ValueError as e:
        if not e.args or e.args[0] != code:
            fail("%s 错误编号 %r 期望 %d" % (tag, e.args[:1], code))
        return
    except Exception as e:  # noqa: BLE001
        fail("%s 抛了 %r 期望 ValueError(%d)" % (tag, type(e).__name__, code))
    fail("%s 未报错（期望 %d）" % (tag, code))


def concurrency(fn, docs, compare, threads=8, rounds=2):
    errors = []
    barrier = threading.Barrier(threads)

    def work(k):
        try:
            barrier.wait()
            for r in range(rounds):
                doc, exp = docs[(k + r) % len(docs)]
                compare(fn(doc), exp, "并发%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    pool = [threading.Thread(target=work, args=(k,)) for k in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    if errors:
        fail(errors[0])
    for doc, exp in docs:
        compare(fn(doc), exp, "并发后复算")


def gate_stable(fn, tag, rounds=1200):
    """稳定性：重复 rounds 次后工作缓冲不再分配、常驻追踪内存不增长、结果与首次一致。"""
    gc.collect()
    first = fn()
    base, peak = _traced(fn)
    last = None
    for _ in range(rounds):
        last = fn()
    final, _peak = _traced(fn)
    if final - base > 4096:
        fail("%s 重复 %d 次后常驻分配增长 %d 字节，超过 4096" % (tag, rounds, final - base))
    if final - base > max(1, int(0.05 * peak)):
        fail("%s 重复 %d 次后常驻分配增长 %d 字节，超过峰值的 5%%"
             % (tag, rounds, final - base))
    if last != first:
        fail("%s 重复 %d 次后结果与首次不一致" % (tag, rounds))
    return peak


def _traced(fn):
    gc.collect()
    tracemalloc.start()
    tracemalloc.reset_peak()
    fn()
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return cur, peak


TOL = Fraction(1, 10 ** 12)


def exact(shards):
    if not shards:
        return []
    L = len(shards[0]["acc"])
    tot = Fraction(0)
    for sh in shards:
        tot += Fraction(float(sh["n"]))
    cols = []
    for i in range(L):
        num = Fraction(0)
        for sh in shards:
            num += Fraction(float(sh["acc"][i]))
        cols.append((num, tot))
    return cols


def same(got, cols, tag):
    try:
        vals = list(got)
    except TypeError:
        fail(tag + " 返回值不可迭代")
    if len(vals) != len(cols):
        fail("%s 分量数 %d != %d" % (tag, len(vals), len(cols)))
    for k, (num, tot) in enumerate(cols):
        g = Fraction(float(vals[k]))
        want = num / tot
        if want == 0:
            if g != 0:
                fail("%s 分量 %d = %r 期望 0" % (tag, k, vals[k]))
        elif abs(g - want) > TOL * abs(want):
            fail("%s 分量 %d = %r 期望 %r（相对误差超过 1e-12）" % (tag, k, vals[k], float(want)))


def run(shards, fn=None):
    fn = core.merge if fn is None else fn
    return fn(shards)


def matrix_shape():
    for case in ("equal", "wide", "single", "skew"):
        sh, L = cases.get(case)
        same(run(sh), exact(sh), case)
        same(run(list(reversed(sh))), exact(sh), case + "/逆序")
    if list(core.merge([])) != []:
        fail("空分片列表应返回空结果")
    if list(core.merge([{"acc": array.array("d"), "n": 1.0}])) != []:
        fail("零分量应返回空结果")
    for case in ("equal", "wide"):
        sh, L = cases.get(case)
        first = core.merge(sh)
        again = core.merge([{"acc": array.array("d", s["acc"]), "n": s["n"]} for s in sh])
        same(again, exact(sh), case + "/新列表")
        same(first, exact(sh), case + "/复用")


def matrix_variant():
    for case in ("equal", "single", "skew", "cancel"):
        sh, L = cases.get(case)
        cols = exact(sh)
        same(run(sh), cols, "变体A/" + case)
        same(run(list(reversed(sh))), cols, "变体B/" + case)
        same(run([sh[0]] + sh), exact([sh[0]] + sh), "变体C/" + case)


def matrix_scale():
    for case, label in (("k4", "4KB"), ("mid", "40KB"), ("bulk", "4MB")):
        sh, L = cases.get(case)
        same(run(sh), exact(sh), "规模" + label)
    gate = interleaved([(c, (lambda s=cases.get(c)[0]: core.merge(s)),
                         len(cases.get(c)[0]) * cases.get(c)[1], 3)
                        for c in ("k4", "mid")], rounds=9)
    sh, L = cases.get("mid")
    core.reset_stats()
    _r, peak = peak_of(lambda: core.merge(sh))
    if peak > PEAK_MAX:
        fail("40KB 输入下单次调用峰值 %d 字节超过 %d" % (peak, PEAK_MAX))
    shown = interleaved([("bulk", (lambda sh=cases.get("bulk")[0]: core.merge(sh)),
                         len(cases.get("bulk")[0]) * cases.get("bulk")[1], 1)],
                        rounds=2, warmup=0)
    sh4, L4 = cases.get("bulk")
    core.reset_stats()
    core.merge(sh4)
    st = core.stats()
    if st["calls"] != 1:
        fail("4MB 输入自报调用次数 %r" % (st["calls"],))
    for case, label in (("k4", "4KB"), ("mid", "40KB"), ("bulk", "4MB")):
        s, L = cases.get(case)
        rate = gate.get(case, shown.get(case))
        print("scale=%s shards=%d elems=%d%s"
              % (label, len(s), len(s) * L,
                 "" if rate is None else " elems_per_s=%.0f" % rate))
    print("peak_bytes=%d" % peak)
    gate_degrade(gate["k4"], gate["mid"], "梯度合并")


def matrix_bad():
    good = [{"acc": array.array("d", [1.0, 2.0]), "n": 4.0}]
    bad = [
        (40001, [{"acc": array.array("d", [1.0, 2.0]), "n": 0.0}]),
        (40001, [{"acc": array.array("d", [1.0, 2.0]), "n": -3.0}]),
        (40001, [{"acc": array.array("d", [1.0, 2.0]), "n": float("nan")}]),
        (40002, [{"acc": array.array("d", [1.0, 2.0]), "n": 1.0},
                 {"acc": array.array("d", [1.0]), "n": 1.0}]),
        (40003, [{"acc": array.array("d", [1.0, float("nan")]), "n": 1.0}]),
        (40003, [{"acc": array.array("d", [float("inf"), 1.0]), "n": 1.0}]),
        (40004, [{"acc": array.array("d", [1.0]), "n": 1.0}] * 65537),
    ]
    for code, sh in bad:
        expect_code(lambda s=sh: core.merge(s), code, "畸形 %d" % code)
    same(run(good), exact(good), "畸形后继续")


def matrix_numeric():
    for case in ("scale", "cancel", "sub"):
        sh, L = cases.get(case)
        same(run(sh), exact(sh), case)
        same(run(list(reversed(sh))), exact(sh), case + "/逆序")


def gate_speedup():
    sh, L = cases.get("gate")
    ops = len(sh) * L
    base = best_rate(lambda: oracle_bin.baseline(sh), ops, rounds=1)
    mine = best_rate(lambda: core.merge(sh), ops, rounds=5)
    gate_speed(mine, base, "梯度合并")
    print("speedup=%.1f base_elems_per_s=%.0f impl_elems_per_s=%.0f"
          % (mine / base if base > 0 else 0.0, base, mine))


def gate_alloc_zero():
    sh, L = cases.get("mid")
    core.merge(sh)
    core.reset_stats()
    for _ in range(ALLOC_ROUNDS):
        core.merge(sh)
    left = int(core.stats().get("alloc", 0))
    if left > 0:
        fail("40KB 输入在 %d 次调用里新分配工作缓冲 %d 次" % (ALLOC_ROUNDS, left))


def gate_concurrent():
    docs = []
    for case in ("equal", "skew", "cancel", "scale"):
        sh, L = cases.get(case, 31)
        docs.append((sh, exact(sh)))
    concurrency(lambda s: core.merge(s), docs, same)


def main():
    matrix_shape()
    matrix_variant()
    matrix_scale()
    matrix_bad()
    matrix_numeric()
    gate_speedup()
    gate_alloc_zero()
    sh, L = cases.get("mid")
    gate_stable(lambda: core.merge(sh), "梯度合并")
    gate_concurrent()
    import bench
    bench.main()
    print("OK gradmerge")
    sys.exit(0)


if __name__ == "__main__":
    main()
