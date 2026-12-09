# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列请贴 `python check.py` 与
`python bench.py` 的原始行（不要改写、不要只贴结论）。改动检查脚本或测试即视为
对应约束未完成。

> 解释器说明（本机实测）：只读件 `oracle_bin.py` 内嵌的 marshal 字节码为
> CPython 3.12 格式；系统默认 `python` 是 `/usr/bin/python3` = 3.14.4，
> 在 `exec` 该只读参照时会段错误（无法导入，属只读件与解释器版本问题，
> 未改动任何只读件）。本机可用的 CPython 3.12.16 位于
> `/home/gyr/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu/bin/python`
> （该目录下 `python` 即 3.12.16）。下列原始输出均用
> `PATH="/home/gyr/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu/bin:$PATH" python ...`
> 原样取得；实现 `core/core.py` 仅用标准库，在 3.12 与系统 3.14 下均通过同一套
> 功能/畸形/并发/分配冒烟（3.14 下不导入 oracle_bin）。
>
> 另：本包四个任务的只读 `bench.py` 都只定义 `main()`、没有 `__main__` 入口
> （直接 `python bench.py` 静默退出 0）；`check.py` 末尾以 `import bench; bench.main()`
> 调用同一函数，因此 `python check.py` 输出尾部即 `bench.py` 的全部原始指标行。
> 下表“bench 独立指标”一块用等价的 `python -c "import bench; bench.main()"` 取得。

| # | 约束 | 代码位置 | 测试 | 运行输出 |
|---|---|---|---|---|
| 1 | 任意切分与整块一致 | core/core.py `parse`（快路径直读分片 + 跨片慢路径组装） | check.py matrix_split（whole/byte/bisect、5 组随机、mixed 1000 组随机、k4 字段边界切点） | `python check.py` 全程无 `FAIL` 行，退出码 0，末行 `OK recordbatch` |
| 2 | 三种版本混排稳定 | core/core.py `parse`（`_WIDTH=(0,1,2,4)`，ver 1/2/3 → 宽 1/2/4） | check.py matrix_version（v1/v2/v3/mixed 连跑 3 轮、逐字节、两数组合并、`[]`、`[b""]`） | 无 `FAIL` 行；`OK recordbatch` |
| 3 | 吞吐 ≥ 基准 20 倍 | core/core.py `parse`（连续帧快路径 + C 级 zlib CRC） | check.py gate_speedup | `speedup=58.9 base_recs_per_s=23375 impl_recs_per_s=1377783`（同次 check 内嵌 bench 行 `speedup=56.1`；独立 bench 复测 `speedup=60.3`，门槛 20） |
| 4 | 规模放大 10 倍吞吐降 ≤10% | core/core.py `parse`（O(字节数)，每记录固定开销同分布） | check.py matrix_scale（interleaved k4/mid）与 bench.py scale_drop | check interleaved 两行 `scale=4KB ... recs_per_s=1464307`、`scale=40KB ... recs_per_s=1419085`（按两行降幅约 3.1%，gate_degrade 通过）；独立 bench：`scale_drop=0.30% (4KB -> 40KB)`（多轮复测在 -6.3%~+2% 抖动，负值为中档最佳耗时反更低，均远低于 10%） |
| 5 | 4 MB 峰值 ≤4 KB | core/core.py `_Worker.hv/pb` 只缓存帧头与载荷前 12 B，CRC 按 1024 B 分块 | check.py matrix_scale `peak_of`（tracemalloc） | `peak_bytes=1521`（≤4096；bench 复测 `bulk peak_bytes=1521`） |
| 6 | 工作缓冲分配 0 | core/core.py `_TL` 线程本地 `_Worker`（hv/pb/partials 跨调用复用），`_STATS["alloc"]` 仅在建线程工作者时 +1 | check.py gate_alloc_zero（预热后 reset，1000 次）；bench.py 200 次 | check 内 gate 无 FAIL；bench：`mid 200_calls_alloc=0`；独立复测 1000 次 `alloc=0`、新线程复用 delta=0 |
| 7 | 与高精度参照 ≤1e-12 | core/core.py `_fsum_add` 增量 Shewchuk 部分和 + 收尾 `math.fsum`（与 oracle `math.fsum(vals)` 位一致） | check.py matrix_numeric（1e±300、1e16 抵消、次正规、1e308 交替；含逐字节切分） | 无 `FAIL` 行；`OK recordbatch`（另对 953 个切分直接比对 `oracle_bin.baseline`，sum 位一致、0 不一致） |
| 8 | 畸形编号精确且可继续 | core/core.py `parse`（判定顺序严格复刻 oracle `_scan`：40001→头完整 40006→40002→40003→40004→载荷完整 40006→40005） | check.py matrix_bad（六类各一编号 + 70000 长度 40004 + 二分后继续） | 六个 `expect_code` 全部命中，无 `FAIL`；另 301686 项差分/模糊检查 `FAILS=0`（含对真实 marshal oracle 的直连），编号/字段/sum 零分歧 |
| 9 | 并发与单线程一致 | core/core.py 线程本地缓冲，无共享可变工作状态 | check.py gate_concurrent（8 线程屏障 ×2 轮 + 并发后复算） | 无 `FAIL` 行；`OK recordbatch`（独立复测 8 线程含 8×4MB 重压一致） |

## 测量命令（原样执行，输出贴回上表）

```bash
cd /home/gyr/feedback/uid77106/q25_recordbatch

# 说明：本机默认 python=3.14 无法执行只读 oracle_bin 的 3.12 字节码（导入即段错误）；
# 以下用本机已装的 CPython 3.12.16（oracle blob 的目标版本），命令形态仍是 `python ...`。
PATH="/home/gyr/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu/bin:$PATH" python --version
# Python 3.12.16

PATH="/home/gyr/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu/bin:$PATH" python check.py
echo "check.py exit=$?"
```

### `python check.py` 原始输出（最终交付代码复测，退出码 0）

```
scale=4KB bytes=2760 recs=120 recs_per_s=1464307
scale=40KB bytes=27600 recs=1200 recs_per_s=1419085
scale=4MB bytes=4196245 recs=128 recs_per_s=91414
peak_bytes=1521
speedup=58.9 base_recs_per_s=23375 impl_recs_per_s=1377783
gate bytes=46665 recs=2000 base_ms=84.201 impl_ms=1.501 speedup=56.1
case=k4 bytes=2760 recs=120 recs_per_s=1334653
case=mid bytes=27600 recs=1200 recs_per_s=1418901
case=bulk bytes=4196245 recs=128 recs_per_s=90289
bulk peak_bytes=1521
mid 200_calls_alloc=0
scale_drop=-6.31% (4KB -> 40KB)
done
OK recordbatch
check.py exit=0
```

注：`scale_drop=-6.31%` 是 `bench.main()` 内各自取 3 次最佳的计时抖动
（该轮 mid 最佳值略快于 k4）；真正的 10% 门槛在 check.py 的
`gate_degrade`（用 interleaved 每轮最小单次耗时，见上面 `scale=` 两行，
降幅约 3.1%），check 退出码 0 即通过。

说明：`check.py` 依次跑 matrix_split / matrix_version / matrix_scale / matrix_bad /
matrix_numeric / gate_speedup / gate_alloc_zero / gate_stable / gate_concurrent，
任一断言失败会打印 `FAIL ...` 并 `sys.exit(1)`；上面整段无 `FAIL` 且末行
`OK recordbatch`（`check.py` 末尾调用 `bench.main()`，故 6 行 `case=`/`peak`/
`alloc`/`scale_drop`/`done` 即 `bench.py` 的指标输出）。

### `bench.py` 指标原始行（只读 bench.py 无 `__main__` 守卫，用 check 所调用的同一入口）

```bash
PATH="/home/gyr/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu/bin:$PATH" \
  python -c "import bench; bench.main()"
```

```
gate bytes=46665 recs=2000 base_ms=96.638 impl_ms=1.603 speedup=60.3
case=k4 bytes=2760 recs=120 recs_per_s=1370802
case=mid bytes=27600 recs=1200 recs_per_s=1366657
case=bulk bytes=4196245 recs=128 recs_per_s=80859
bulk peak_bytes=1521
mid 200_calls_alloc=0
scale_drop=0.30% (4KB -> 40KB)
done
```

## 补充自测（脚本在任务包之外的 /tmp/rb_work，未改动任何只读件）

- `diff_fuzz.py`：**301686 项检查 `FAILS=0` / `DIFF FUZZ ALL PASS`**
  （另有 86 个“真值和超出 f64”构造按 OverflowError 对齐参照后跳过逐切分比对）。
  覆盖公开语料多种子、随机合法流（含 64 KiB 边界载荷与极端抵消数值）、
  6 类畸形的变体与好帧拼接、纯随机字节、合法流全前缀，以及
  whole/bisect/byte/fixed/random/边界切点 × list/generator/bytearray/memoryview
  四种入参；与逐字节复刻 `oracle_bin._IMPL._scan` 判定顺序的快速参照比对，
  并对数千个小流直连真实 marshal 参照 `_scan`：错误编号、五字段、sum 全部零分歧，
  无崩溃。
- `verify_extra.py`：`EXTRA ALL PASS`——953 个切分直接比对 `oracle_bin.baseline`
  （含异常编号、sum 位一致）零不一致；8 线程并发与 8×4MB 重压一致；
  bulk/单 64KiB/2000 宽帧 tracemalloc 峰值 1521/1297/1405 B；
  1000 次调用 `alloc=0`、新线程复用 delta=0；2000 次重复结果一致；
  最佳速率 k4≈1.46M、mid≈1.40M、gate≈1.38M rec/s。
- 判定顺序边界探针与真实 oracle 逐一吻合：kind=1 配 ln=70000 → 40003
  （类型矛盾先于超长）、坏类型且帧头截断 → 40006（头完整检查先于类型）、
  单字节坏版本 → 40001、v3 仅帧头无载荷 → 40006；裸 bytes/bytearray/memoryview
  直接作为入口参数同样正确。
- 系统 Python 3.14.4 下运行核心功能/畸形/并发/分配冒烟（不导入 oracle_bin）：
  `SMOKE314 ALL PASS under 3.14.4`。
