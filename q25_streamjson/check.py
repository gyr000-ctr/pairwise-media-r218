
"""公开验收：切分 / 变体 / 规模 / 畸形 / 数值五张矩阵 + 两条参照 + 速率/内存/分配。"""
import gc
import math
import sys
import threading
import time
import tracemalloc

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


def expected(entries):
    if not entries:
        return {"n": 0, "sum": 0.0, "min": 0.0, "max": 0.0, "neg": 0, "exp": 0}
    vals = [v for v, _e, _n in entries]
    return {"n": len(vals), "sum": math.fsum(vals), "min": min(vals), "max": max(vals),
            "neg": sum(1 for _v, _e, ng in entries if ng),
            "exp": sum(1 for _v, e, _n in entries if e)}


def same(got, exp, tag):
    if not isinstance(got, dict):
        fail(tag + " 结果不是字典")
    for k in ("n", "neg", "exp"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in ("min", "max", "sum"):
        g = float(got.get(k, 0.0))
        e = float(exp[k])
        if g != e and abs(g - e) > REL * max(1.0, abs(e)):
            fail("%s %s=%r 期望 %r（相对误差超过 %r）" % (tag, k, g, e, REL))


def run(parts, fn=None):
    fn = core.parse if fn is None else fn
    return fn(parts)


def matrix_split():
    for case in ("small", "wide", "expo", "tiny", "scale", "cancel", "sub"):
        data, entries = cases.get(case)
        exp = expected(entries)
        for mode in ("whole", "byte", "bisect"):
            same(run(cases.split(data, mode)), exp, "%s/%s" % (case, mode))
        for s, k in ((1, 2), (2, 5), (3, 23), (4, 97)):
            same(run(cases.split(data, "random", seed=s, k=k)), exp, "%s/rand%d" % (case, s))
    data, entries = cases.get("wide")
    exp = expected(entries)
    for seed in range(1000):
        same(run(cases.split(data, "random", seed=seed, k=1 + seed % 40)), exp,
             "wide/rand%d" % seed)
    data, entries = cases.get("tiny")
    exp = expected(entries)
    for i in range(1, len(data)):
        same(run([data[:i], data[i:]]), exp, "tiny/cut%d" % i)
    marks = [i for i, b in enumerate(data) if b in b".-eE+"]
    if not marks:
        fail("tiny 语料里没有字面量边界字节")
    for i in marks:
        same(run([data[:i], data[i:i + 1], data[i + 1:]]), exp, "tiny/tok%d" % i)
        same(run([data[:i + 1], data[i + 1:]]), exp, "tiny/tok+1_%d" % i)


def matrix_variant():
    small = cases.get("small")
    expo = cases.get("expo")
    wide = cases.get("wide")
    same(run([small[0]]), expected(small[1]), "变体A")
    same(run([expo[0]]), expected(expo[1]), "变体B")
    same(run([wide[0]]), expected(wide[1]), "变体C")
    same(run([small[0]]), expected(small[1]), "变体回切A")
    same(run(cases.split(small[0], "byte")), expected(small[1]), "变体A逐字节")
    same(run(cases.split(expo[0], "bisect")), expected(expo[1]), "变体B二分")
    empty = core.parse([])
    same(empty, expected([]), "空片段序列")
    same(core.parse([b""]), expected([]), "零长片段")
    same(core.parse([b"  \n\t "]), expected([]), "纯空白")


def matrix_scale():
    for case, label in (("k4", "4KB"), ("mid", "60KB"), ("med", "400KB"), ("bulk", "4MB")):
        data, entries = cases.get(case)
        same(run((data,)), expected(entries), "规模" + label)
    gate = interleaved([(c, (lambda d=cases.get(c)[0]: core.parse((d,))),
                         len(cases.get(c)[1]), 3)
                        for c in ("k4", "mid")], rounds=9)
    shown = interleaved([(c, (lambda d=cases.get(c)[0]: core.parse((d,))),
                          len(cases.get(c)[1]), 1)
                         for c in ("med", "bulk")], rounds=3, warmup=0)
    data, entries = cases.get("bulk")
    core.reset_stats()
    _r, peak = peak_of(lambda: core.parse((data,)))
    st = core.stats()
    if peak > PEAK_MAX:
        fail("4MB 输入下单次调用峰值 %d 字节超过 %d" % (peak, PEAK_MAX))
    if st["records"] != len(entries):
        fail("4MB 输入下自报条数 %d != %d" % (st["records"], len(entries)))
    for case, label in (("k4", "4KB"), ("mid", "60KB"), ("med", "400KB"), ("bulk", "4MB")):
        d, e = cases.get(case)
        rate = gate.get(case, shown.get(case))
        print("scale=%s bytes=%d nums=%d nums_per_s=%.0f"
              % (label, len(d), len(e), rate))
    print("peak_bytes=%d" % peak)
    gate_degrade(gate["k4"], gate["mid"], "数字数组流")


def matrix_bad():
    cases_bad = [
        (b"[1, x]", 40001),
        (b"[1,\x00]", 40001),
        (b"[1..2]", 40002),
        (b"[1e]", 40002),
        (b"[+5]", 40002),
        (b"[1e400]", 40003),
        (b"[-1e400]", 40003),
        (b"[1] 2", 40004),
        (b"[1, 2", 40005),
    ]
    for data, code in cases_bad:
        expect_code(lambda d=data: core.parse((d,)), code, "畸形 %d %r" % (code, data))
    small = cases.get("small")
    same(run(cases.split(small[0], "byte")), expected(small[1]), "畸形后继续")


def matrix_numeric():
    for case in ("scale", "cancel", "sub", "mixed"):
        data, entries = cases.get(case)
        exp = expected(entries)
        same(run((data,)), exp, case)
        same(run(cases.split(data, "byte")), exp, case + "/byte")
    extra = (b"[1e-300, 1e300, -1e300, -1e-300, 5e-324, -5e-324]", None)
    got = core.parse([extra[0]])
    exp = {"n": 6, "sum": 0.0, "min": -1e300, "max": 1e300, "neg": 3, "exp": 6}
    same(got, exp, "极值抵消")


def gate_speedup():
    data, entries = cases.get("gate")
    parts = cases.split(data, "fixed", k=8)
    base = best_rate(lambda: oracle_bin.baseline([bytes(p) for p in parts]), len(entries), rounds=1)
    mine = best_rate(lambda: core.parse(parts), len(entries), rounds=5)
    gate_speed(mine, base, "数字数组流")
    print("speedup=%.1f base_nums_per_s=%.0f impl_nums_per_s=%.0f"
          % (mine / base if base > 0 else 0.0, base, mine))


def gate_alloc_zero():
    data, _entries = cases.get("k4")
    core.parse((data,))
    core.reset_stats()
    for _ in range(ALLOC_ROUNDS):
        core.parse((data,))
    left = int(core.stats().get("alloc", 0))
    if left > 0:
        fail("4 KB 输入在 %d 次调用里新分配工作缓冲 %d 次" % (ALLOC_ROUNDS, left))


def gate_concurrent():
    docs = []
    for case, seed in (("small", 11), ("wide", 12), ("expo", 13), ("cancel", 14)):
        data, entries = cases.get(case, seed)
        docs.append((cases.split(data, "byte"), expected(entries)))
    concurrency(lambda parts: core.parse(parts), docs, same)


def main():
    matrix_split()
    matrix_variant()
    matrix_scale()
    matrix_bad()
    matrix_numeric()
    gate_speedup()
    gate_alloc_zero()
    data, _entries = cases.get("k4")
    gate_stable(lambda d=data: core.parse((d,)), "数字数组流")
    gate_concurrent()
    import bench
    bench.main()
    print("OK streamjson")
    sys.exit(0)


if __name__ == "__main__":
    main()
