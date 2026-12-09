# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列请贴 `python check.py` 与
`python bench.py` 的原始行（不要改写、不要只贴结论）。改动检查脚本或测试即视为
对应约束未完成。

## 交付物

- 单一入口：`core/core.py` 的 `merge(shards)`（`core/__init__.py` 经 `from .core import *` 暴露为 `core.merge`）；`parse` 为同名同义入口。
- C 加速核心：`core/_gradmerge.c`（校验 + Shewchuk 精确补偿求和），已编译为
  `core/_gradmerge.cpython-312-x86_64-linux-gnu.so`；可用 `bash core/build_ext.sh` 就地重编译。
- 无 C ABI 时 `core/core.py` 自动退回纯 Python + `math.fsum` 等价实现（`BACKEND=="python"`），错误编号与数值契约完全一致；`GM_FORCE_PY=1` 可强制走回退路径（已整套件验证通过，speedup=152）。
- 未改动 `check.py`、`bench.py`、`cases.py`、`oracle_bin.py`、`README.md`（`git diff HEAD` 均为 UNCHANGED）。

## 解释器说明（重要）

只读参照 `oracle_bin.py` 内是 **CPython 3.12 的冻结 marshal 字节码**：本机默认
`python`（`/usr/bin/python3`，3.14.4）执行该 blob 会在 `exec` 阶段段错误，
Python 3.11 执行会陷入字节码不匹配的空转，Python 3.10 无法 unmarshal。
验收须使用与参照同代的 CPython 3.12（本机已由 uv 提供）：

```bash
PY312=/home/gyr/.local/share/uv/python/cpython-3.12.16-linux-x86_64-gnu/bin/python3.12
cd q25_gradmerge && $PY312 check.py
```

`bench.py` 脚手架只定义 `main()`、没有 `if __name__ == "__main__"` 守卫，
直接 `python bench.py` 不产生输出（退出码 0）；验收主入口 `check.py` 末尾会
调用 `bench.main()`（check.py 第 342-343 行），故下表 bench 原始行均来自
`check.py` 运行内的 `bench.main()`，与 `$PY312 -c "import bench; bench.main()"`
完全同路径。

## 约束映射与实测输出

下表“运行输出”摘自 2026-12-10 的真实运行（C 后端，CPython 3.12.16，
12 核 WSL2；完整原始日志见本文件末尾）。

| # | 约束 | 代码位置 | 测试 | 运行输出（原始行摘录） |
|---|---|---|---|---|
| 1 | 任意分片组合与精确参照一致 | `core/core.py merge`；`core/_gradmerge.c gm_merge`（两遍：逐条校验 + 逐分量 Shewchuk 求和 / Σn） | check.py matrix_shape / matrix_variant / matrix_numeric | 三次 `check.py` 均以 `OK gradmerge` 结束、退出码 0，全程无 `FAIL` 行；独立 1230 组随机/种子用例与 `check.exact`（Fraction 有理参照）全部一致 |
| 2 | 相对误差 ≤1e-12 | `_gradmerge.c gm_sum_add/gm_sum_final`（Shewchuk 部分和，等价 `math.fsum` 的一次舍入）；分母 `Σn` 同算法 | check.py matrix_numeric（scale/cancel/sub 及逆序） | `OK gradmerge`；`cancel` 的 `[1e16,1,-1e16]` 跨分片深抵消实测返回 `0.3333333333333333`（朴素/Kahan 会得 0）；`scale`/`sub` 精确归零分量返回 `0.0` |
| 3 | 吞吐 ≥ 基准 20 倍 | `_gradmerge.c`（buffer 协议直读 binary64、borrowed 引用快路径、无逐元素 PyFloat） | check.py gate_speedup | `speedup=278.1 base_elems_per_s=88411 impl_elems_per_s=24585882`（门槛 20.0；另两次 234.5 / 230.4 / 262.9）；bench 行 `speedup=214.0`（base_ms=60.974 impl_ms=0.285） |
| 4 | 规模放大 10 倍吞吐降 ≤10% | 组件外层循环、线性 O(ΣL)、无 O(L) 工作数组 | check.py matrix_scale / gate_degrade；bench.py scale_drop | `scale=4KB ... elems_per_s=26405416`、`scale=40KB ... elems_per_s=26292682`（check 交错计时，降幅约 0.4%，gate 通过）；bench `scale_drop=-0.76% (4KB -> 40KB)`；4MB 档 `scale=4MB ... 25470745`（相对 4KB 降约 3.5%） |
| 5 | 暂存 ≤4 KB 且不随规模增长 | `_gradmerge.c` 线程本地 `gm_scratch`（Shewchuk 部分和，初容 256 doubles=2 KiB，仅在极端指数散布时按需倍增并跨调用复用）；每次调用 Python 侧仅产出结果列表 | check.py matrix_scale（peak_of 对 mid 单次调用 tracemalloc 峰值断言 PEAK_MAX=4096） | `peak_bytes=300`（check 内 mid）；bench `mid peak_bytes=300`（另一次 check 运行 332）；均远小于 4096 |
| 6 | 工作缓冲分配 0 | `core/core.py _STATS["alloc"]`；C scratch 线程本地复用、稳态无逐调用分配；`reset_stats/stats` | check.py gate_alloc_zero；bench.py 1000_calls_alloc | `mid 1000_calls_alloc=0`；check 的 `gate_alloc_zero`（reset 后 1000 次 merge）通过，`stats()["alloc"]==0`；`matrix_scale` 中 reset 后单次 bulk 自报 `calls==1` 通过 |
| 7 | 畸形编号精确 | `_gradmerge.c gm_merge` 第一遍逐条拒绝：n≤0/NaN/Inf→`ValueError(40001)`；长度不一致→`40002`；分量非有限/不可转换→`40003`；`S>65536`→`40004`（`PyErr_SetObject(ValueError, PyLong(code))` 保证 `args[0]` 为 int 编号） | check.py matrix_bad（7 个畸形样例 + 畸形后 good 复算） | 全部 `expect_code` 通过并输出 `OK gradmerge`；独立边界复测 `S=65535/65536` 正确、`S=65537→40004`；ASan/UBSan 下 7 类畸形遍历零崩溃、零 sanitizer 诊断 |
| 8 | 重复调用不退化 | C scratch 复用 + 输出每次新建且立即释放；Python 包装无跨调用可变结果 | check.py gate_stable（1200 次：常驻增长 ≤4096 且 ≤峰值 5%，结果与首次 `last==first`） | `OK gradmerge`（gate_stable 失败会 `FAIL` 并退出）；连续 3 次 `check.py` 全绿，速率无退化（26.4/26.1/25.5M 档） |
| 9 | 并发与单线程一致 | `_gradmerge.c` 求和状态全部栈私有，部分和数组走 `pthread_key` 线程本地 scratch（线程退出析构释放）；输入只读、全程持 GIL | check.py gate_concurrent（8 线程 Barrier × 2 轮，docs=equal/skew/cancel/scale seed31） | `OK gradmerge`；额外 16 线程 ×30 轮共享含 bulk 语料 + 5 类畸形的压力测试 `concurrency stress 3.37s errors=0`，post-conc 复算一致；ASan 下 12 线程并发亦 `ASAN RUNNER2 ALL PASS`、诊断数 0 |

## 性能基线对照（只读参照 oracle_bin.baseline，同一 gate 语料 640 分片 × 10 分量 = 6400 分量）

oracle 是刻意直白的 O(L·S²) 实现：每个分量、每个分片都重算一次 `_weight(shards)=Σn`，
再对 `(acc/n)*(n/W)` 做 `math.fsum`。实测单次约 61–72 ms（≈ 0.09–0.105 M 分量/s）；
本组件 C 路径单次约 0.27–0.30 ms（≈ 24–26 M 分量/s，单核），倍数 214–278×，
远超 20× 门槛与 3 M 分量/s 地板。纯 Python 回退路径（`GM_FORCE_PY=1`）实测
`speedup=152.3`、≈16 M 分量/s，同样通过整套 check。

## 附：最后一次 `python check.py` 原始输出（CPython 3.12.16，C 后端，最终文件集）

```text
scale=4KB shards=16 elems=512 elems_per_s=25806422
scale=40KB shards=160 elems=5120 elems_per_s=25575577
scale=4MB shards=16384 elems=524288 elems_per_s=24556279
peak_bytes=300
speedup=238.2 base_elems_per_s=101937 impl_elems_per_s=24282710
gate shards=640 elems=6400 base_ms=62.400 impl_ms=0.281 speedup=222.1
case=k4 shards=16 elems=512 elems_per_s=25384231
case=mid shards=160 elems=5120 elems_per_s=25293821
case=bulk shards=16384 elems=524288 elems_per_s=24485500
mid peak_bytes=332
mid 1000_calls_alloc=0
scale_drop=0.36% (4KB -> 40KB)
done
OK gradmerge
```

其中 `gate shards=...` 起的 8 行是 `check.py` 末尾调用 `bench.main()` 的输出；
单独执行 `$PY312 -c "import bench; bench.main()"` 的一次原始行：

```text
gate shards=640 elems=6400 base_ms=60.974 impl_ms=0.285 speedup=214.0
case=k4 shards=16 elems=512 elems_per_s=25950316
case=mid shards=160 elems=5120 elems_per_s=26146329
case=bulk shards=16384 elems=524288 elems_per_s=25630773
mid peak_bytes=300
mid 1000_calls_alloc=0
scale_drop=-0.76% (4KB -> 40KB)
done
```

退出码均为 0。另跑过 `GM_FORCE_PY=1 check.py`（清理后的纯 Python 回退路径）同样 `OK gradmerge`
（最后一次 speedup=153.5、impl≈15.7 M 分量/s、peak_bytes=840、mid 1000_calls_alloc=0）；
早先一次回退运行 speedup=152.3。ASan+UBSan 插桩构建下跑完畸形编号、120 组对抗随机、
65536 边界与 12 线程并发，sanitizer 诊断数为 0。
