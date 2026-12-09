
"""公开验收：分段 / 变体 / 规模 / 畸形 / 数值五张矩阵 + 两条参照 + 速率/内存/分配。"""
import gc
import math
import sys
import threading
import time
import tracemalloc
from decimal import Decimal, getcontext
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


getcontext().prec = 60
TOL = Decimal("1e-12")


def windows(seg, window):
    data = []
    out = []
    for chunk in seg:
        for v in chunk:
            data.append(float(v))
        out.append(list(data) if len(data) <= window else data[len(data) - window:])
    return out


def exact(seg, window):
    res = []
    for win in windows(seg, window):
        n = len(win)
        if n == 0:
            res.append((0, Decimal(0), Decimal(0)))
            continue
        tot = Fraction(0)
        for v in win:
            tot += Fraction(v)
        mean = tot / n
        ss = Fraction(0)
        for v in win:
            d = Fraction(v) - mean
            ss += d * d
        var = ss / n
        if var == 0:
            std = Decimal(0)
        else:
            std = (Decimal(var.numerator) / Decimal(var.denominator)).sqrt()
        md = Decimal(mean.numerator) / Decimal(mean.denominator)
        res.append((n, md, std))
    return res


def same(got, exp, tag):
    try:
        rows = list(got)
    except TypeError:
        fail(tag + " 返回值不可迭代")
    if len(rows) != len(exp):
        fail("%s 段数 %d != %d" % (tag, len(rows), len(exp)))
    for k, (row, want) in enumerate(zip(rows, exp)):
        try:
            cnt, mu, sd = row
        except (TypeError, ValueError):
            fail("%s 第 %d 段不是三项序列" % (tag, k))
        if int(cnt) != want[0]:
            fail("%s 第 %d 段样本数 %r != %d" % (tag, k, cnt, want[0]))
        for name, gv, wv in (("均值", mu, want[1]), ("标准差", sd, want[2])):
            gd = Decimal(float(gv))
            wd = wv
            if wd == 0:
                if gd != 0:
                    fail("%s 第 %d 段%s %r 期望 0" % (tag, k, name, gv))
            elif abs(gd - wd) > TOL * abs(wd):
                fail("%s 第 %d 段%s %r 与精确值 %s 相对误差超过 1e-12"
                     % (tag, k, name, gv, str(wd)[:24]))


def run(seg, window, fn=None):
    fn = core.apply if fn is None else fn
    return fn(seg, window)


def fresh(seg):
    return [list(s) for s in seg]


def matrix_split():
    for case in ("steady", "ramp", "spike", "nearconst", "tiny2", "scale"):
        seg, window = cases.get(case)
        exp = exact(seg, window)
        same(run(fresh(seg), window), exp, case)
        same(run([list(s) for s in seg], window), exp, case + "/重取")
    seg, window = cases.get("steady")
    exp = exact(seg, window)
    for seed in range(200):
        rnd = __import__("random").Random(seed)
        flat = []
        for s in seg:
            flat.extend(s)
        cuts = sorted(rnd.sample(range(1, len(flat)), 5))
        parts = []
        prev = 0
        for c in cuts:
            parts.append(flat[prev:c])
            prev = c
        parts.append(flat[prev:])
        same(core.apply(parts, window), exact([parts], window)[0:1] * 0 if False else
             exact(parts, window), "steady/rand%d" % seed)
    empty = []
    if list(core.apply(empty, 8)) != []:
        fail("空段序列应返回空列表")
    same(core.apply([[]], 8), [(0, Decimal(0), Decimal(0))], "空段")


def matrix_variant():
    for window in (1, 2, 7, 48, 4096):
        seg, _w = cases.get("steady")
        same(run(fresh(seg), window), exact(seg, window), "窗口%d" % window)
    seg, window = cases.get("ramp")
    same(run(fresh(seg), window), exact(seg, window), "变体A")
    seg2, window2 = cases.get("spike")
    same(run(fresh(seg2), window2), exact(seg2, window2), "变体B")
    same(run(fresh(seg), window), exact(seg, window), "变体回切A")


def matrix_scale():
    for case, label in (("k4", "4KB"), ("mid", "40KB"), ("bulk", "4MB")):
        seg, window = cases.get(case)
        same(run(fresh(seg), window), exact(seg, window), "规模" + label)
    gate = interleaved([(c, (lambda s=cases.get(c)[0], w=cases.get(c)[1]: core.apply(s, w)),
                         sum(len(x) for x in cases.get(c)[0]), 3)
                        for c in ("k4", "mid")], rounds=9)
    seg, window = cases.get("mid")
    core.reset_stats()
    _r, peak = peak_of(lambda: core.apply(seg, window))
    if peak > PEAK_MAX:
        fail("40KB 输入下单次调用峰值 %d 字节超过 %d" % (peak, PEAK_MAX))
    shown = interleaved([("bulk", (lambda sg=cases.get("bulk")[0], wd=cases.get("bulk")[1]:
                         core.apply(sg, wd)), sum(len(x) for x in cases.get("bulk")[0]), 1)],
                        rounds=2, warmup=0)
    seg4, window4 = cases.get("bulk")
    st = core.stats()
    if st["calls"] < 1:
        fail("4MB 输入未记录调用次数")
    for case, label in (("k4", "4KB"), ("mid", "40KB"), ("bulk", "4MB")):
        seg, window = cases.get(case)
        rate = gate.get(case, shown.get(case))
        print("scale=%s samples=%d window=%d%s"
              % (label, sum(len(s) for s in seg), window,
                 "" if rate is None else " samples_per_s=%.0f" % rate))
    print("peak_bytes=%d" % peak)
    gate_degrade(gate["k4"], gate["mid"], "在线统计")


def matrix_bad():
    bad = [
        (40001, [], 0),
        (40001, [], -5),
        (40002, [], 65537),
        (40003, [[1.0, float("nan")]], 8),
        (40004, [[1.0, float("inf")]], 8),
        (40004, [[float("-inf")]], 8),
    ]
    for code, seg, window in bad:
        expect_code(lambda s=seg, w=window: core.apply(s, w), code, "畸形 %d" % code)
    seg, window = cases.get("steady")
    same(run(fresh(seg), window), exact(seg, window), "畸形后继续")


def matrix_numeric():
    for case in ("nearconst", "scale", "tiny2", "spike"):
        seg, window = cases.get(case)
        same(run(fresh(seg), window), exact(seg, window), case)


def gate_speedup():
    seg, window = cases.get("gate")
    ops = sum(len(s) for s in seg)
    base = best_rate(lambda: oracle_bin.baseline(seg, window), ops, rounds=1)
    mine = best_rate(lambda: core.apply(seg, window), ops, rounds=5)
    gate_speed(mine, base, "在线统计")
    print("speedup=%.1f base_samples_per_s=%.0f impl_samples_per_s=%.0f"
          % (mine / base if base > 0 else 0.0, base, mine))


def gate_alloc_zero():
    seg, window = cases.get("mid")
    core.apply(seg, window)
    core.reset_stats()
    for _ in range(200):
        core.apply(seg, window)
    left = int(core.stats().get("alloc", 0))
    if left > 0:
        fail("40KB 输入在 200 次调用里新分配窗口缓冲 %d 次" % left)


def gate_concurrent():
    docs = []
    for case in ("steady", "nearconst", "scale", "spike"):
        seg, window = cases.get(case, 41)
        docs.append(((seg, window), exact(seg, window)))
    concurrency(lambda doc: core.apply(fresh(doc[0]), doc[1]), docs, same)


def main():
    matrix_split()
    matrix_variant()
    matrix_scale()
    matrix_bad()
    matrix_numeric()
    gate_speedup()
    gate_alloc_zero()
    seg, window = cases.get("mid")
    gate_stable(lambda: core.apply(seg, window), "在线统计", rounds=200)
    gate_concurrent()
    import bench
    bench.main()
    print("OK onlinevar")
    sys.exit(0)


if __name__ == "__main__":
    main()
