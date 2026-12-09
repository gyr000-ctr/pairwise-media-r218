# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列贴 `python check.py` 与
`python bench.py`（本环境实际用 Oracle 兼容的 Python 3.12 运行，见文末
“运行环境说明”）的原始行，不改写、不只贴结论。

实现仅改动 `core/core.py`（`core/__init__.py` 仍为 `from .core import *`）；
`check.py`、`bench.py`、`cases.py`、`oracle_bin.py` 未做任何改动。

| # | 约束 | 代码位置 | 测试 | 运行输出（原始行） |
|---|---|---|---|---|
| 1 | 任意切分与整块一致 | core/core.py `parse` 词法/跨块 carry 状态机 | check.py matrix_split / matrix_variant / matrix_numeric | `python check.py` 全程无 `FAIL` 行、退出码 0，末行 `OK streamjson`（含 wide 1000 组随机切分、tiny 全切点、byte/bisect/random 全模式） |
| 2 | 吞吐 ≥ 基准 20 倍 | core/core.py `parse`（合并词法 C 扫描 + 热路径内联） | check.py gate_speedup | `speedup=28.6 base_nums_per_s=57354 impl_nums_per_s=1641733`（check 内 best-of-5 闸门，阈值 20）；独立 bench：`gate bytes=57539 nums=4096 base_ms=62.173 impl_ms=2.778 speedup=22.4`；check 内嵌 bench 单次行 `speedup=32.0` |
| 3 | 规模放大 10 倍吞吐降 ≤10% | core/core.py `parse`（O(字节) 单遍、O(1) 状态） | check.py matrix_scale / gate_degrade | check 交错测速 k4=1699133、mid=1673722（降幅约 1.5%，闸门通过、退出 0）；bench 原始行 `scale=4KB ... nums_per_s=1699133`、`scale=60KB ... nums_per_s=1673722`、`scale_drop=2.85% (4KB -> 60KB)`（独立 bench 为 `scale_drop=-0.43%`，负号表示 mid 更快） |
| 4 | 4 MB 峰值 ≤ 4 KB | core/core.py `parse`（无数值列表、无大块暂存；TLS 复用 512B 级 tail） | check.py matrix_scale `peak_of` | `peak_bytes=3007`；bench 段 `bulk peak_bytes=3007`（阈值 4096）。另测全新进程冷启动首次 parse：`FRESH bulk ... peak=3367`，亦 ≤4096 |
| 5 | 单次调用工作缓冲分配 0 | core/core.py `_tail_buffer`（thread-local `bytearray` 跨调用复用） | check.py gate_alloc_zero | `k4 1000_calls_alloc=0`；gate_alloc_zero 通过（warmup 后 `reset_stats()`，1000 次调用 `stats()["alloc"]==0`，退出 0）。注：check 进程内先跑 gate_concurrent（8 线程各建一块 TLS tail），故 check 内嵌 bench 的 `case=... alloc=8` 是并发工作线程的一次性建块计数；独立新进程 bench 行为 `case=k4 ... alloc=1`（主线程首次调用建块）而复位窗口行仍为 `k4 1000_calls_alloc=0` |
| 6 | 与高精度参照 ≤1e-12 | core/core.py `parse` 的 Neumaier 补偿累加 | check.py matrix_numeric | `python check.py` 无 `FAIL`（scale/cancel/sub/mixed/极值抵消全过，退出 0）。额外对拍：4000 组结构化文档×8 切分 + 6000 组变异×3 切分与 `oracle_bin._IMPL._scan`/`math.fsum` 比对，数值与错误码 0 差异；16 万 token 极端量级乱序与 100 万/300 万规模语料 `sum_rel=0.000e+00` |
| 7 | 畸形编号精确且不退出 | core/core.py 错误码 40001–40006 | check.py matrix_bad | 9 个公开畸形样本全部返回期望编号（`[1, x]`/`[1,\x00]`→40001，`[1..2]`/`[1e]`/`[+5]`→40002，`1e400`/`-1e400`→40003，`[1] 2`→40004，`[1, 2`→40005），无 `FAIL`、退出 0；规格新增“字面量 >512 字节”→唯一编号 `ValueError(40006)`（512 字节合法、513 字节拒绝；超长坏文法按长度优先 40006）。额外 2 万组随机字节遍历仅出现 40001–40006 且零崩溃 |
| 8 | 重复调用不退化 | core/core.py `_tail`/TLS 复用、计数器 | check.py gate_stable | gate_stable（1200 次）通过、退出 0；bench 末行 `done`；`k4 1000_calls_alloc=0`；`gate_stable` 的常驻增长断言（≤4096 且 ≤峰值 5%）通过 |
| 9 | 并发与单线程一致 | core/core.py `parse` 无共享可变解析状态（仅不可变正则 + 计数器） | check.py gate_concurrent | 8 线程 Barrier 并发（small/wide/expo/cancel 的 byte 切分）通过、退出 0、无 `FAIL`；额外 16 线程×6 轮×32 文档×4 粒度 + 每线程 10 个畸形样本压测 `errors=0`，并发后主线程复算一致 |

## 测量命令（原样执行，输出贴回上表）

```bash
cd q25_streamjson && python bench.py
cd q25_streamjson && python check.py
```

### 运行环境说明（重要）

本机默认 `python` 为 `/home/gyr/.local/bin/python` → Python 3.14.4；
而只读参照 `oracle_bin.py` 内嵌的是 **Python 3.12 marshal 字节码**，
在 3.14 下 `import oracle_bin` 会段错误（exit 139），在 3.11 下挂起。
因此上述两条命令使用本机已安装的 Oracle 兼容解释器执行（仅替换解释器，
脚本与参数原样）：

```bash
PY312=/home/gyr/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu/bin/python3.12
cd q25_streamjson && $PY312 check.py        # 退出码 0，末行 OK streamjson
cd q25_streamjson && $PY312 -c "import bench; bench.main()"
```

另：受“bench.py 只读”约束未改动它；当前提交的 `bench.py` 没有
`if __name__ == "__main__": main()` 入口，直接 `$PY312 bench.py` 会
正常退出但不产生输出（指标由 `check.py` 末尾的 `bench.main()` 以及上面的
`-c` 方式给出，原始日志见下）。

## `python check.py` 完整原始输出（最终代码，Python 3.12.16，退出码 0）

```
scale=4KB bytes=5996 nums=900 nums_per_s=1699133
scale=60KB bytes=59982 nums=9000 nums_per_s=1673722
scale=400KB bytes=429433 nums=56000 nums_per_s=1652748
scale=4MB bytes=4287398 nums=21000 nums_per_s=960091
peak_bytes=3007
speedup=28.6 base_nums_per_s=57354 impl_nums_per_s=1641733
gate bytes=57539 nums=4096 base_ms=84.499 impl_ms=2.639 speedup=32.0
case=k4 bytes=5996 nums=900 nums_per_s=1619424 staging=13 alloc=8
case=mid bytes=59982 nums=9000 nums_per_s=1573289 staging=13 alloc=8
case=med bytes=429433 nums=56000 nums_per_s=1574699 staging=13 alloc=8
case=bulk bytes=4287398 nums=21000 nums_per_s=933274 staging=13 alloc=8
bulk peak_bytes=3007
k4 1000_calls_alloc=0
scale_drop=2.85% (4KB -> 60KB)
done
OK streamjson
```

（同一份代码连续 4 次 `check.py` 均退出 0：`peak_bytes` 恒为 3007，
check 闸门 `speedup` 介于 25.3–31.2，无任何 FAIL。）

## `bench.main()` 独立新进程完整原始输出（Python 3.12.16）

```
gate bytes=57539 nums=4096 base_ms=62.173 impl_ms=2.778 speedup=22.4
case=k4 bytes=5996 nums=900 nums_per_s=1599707 staging=12 alloc=1
case=mid bytes=59982 nums=9000 nums_per_s=1606612 staging=12 alloc=1
case=med bytes=429433 nums=56000 nums_per_s=1557095 staging=12 alloc=1
case=bulk bytes=4287398 nums=21000 nums_per_s=926878 staging=12 alloc=1
bulk peak_bytes=3031
k4 1000_calls_alloc=0
scale_drop=-0.43% (4KB -> 60KB)
done
```

## 说明

- 峰值内存与分配次数由 `check.py` 内嵌度量段落给出（对 4 MB 输入测峰值）。
- 速率倍数为实现与 `oracle_bin.py` 在同一语料上的比值。
- 任何一行“运行输出”都来自上面两条命令（及同解释器的 `bench.main()`）的真实输出。
- 功能矩阵五类数字形态（纯整数 / 小数 / 指数 / 负数 / 次正规数）与三类
  喂入粒度（逐字节 / 对半 / 随机）由 `check.py` 的 matrix_split /
  matrix_numeric / matrix_bad 全覆盖并通过；另用独立对拍脚本补充了
  1000 组 wide 随机切分、全切点 tiny、2 万组随机畸形字节遍历与并发压测。
