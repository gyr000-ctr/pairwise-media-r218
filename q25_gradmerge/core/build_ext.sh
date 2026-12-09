#!/usr/bin/env bash
# 就地编译 q25_gradmerge 的 C 加速核心 core/_gradmerge.<tag>.so。
#
# 验收用的只读参照 oracle_bin.py 是 CPython 3.12 的冻结字节码，
# 因此验收解释器为 CPython 3.12（本脚本会优先挑选带 Python.h 的 3.12）。
# 产物放在 core/ 内，core/core.py 会按当前解释器 ABI 自动加载；
# 若加载失败，core 自动退回纯 Python 等价实现，行为与错误编号完全一致。
#
# 用法：
#   bash core/build_ext.sh                 # 自动挑选解释器
#   PYTHON=/path/to/python3.12 bash core/build_ext.sh
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

CANDIDATES=()
[ -n "${PYTHON:-}" ] && CANDIDATES+=("$PYTHON")
CANDIDATES+=(
  python3.12
  python3
  /home/gyr/.local/share/uv/python/cpython-3.12.16-linux-x86_64-gnu/bin/python3.12
  /usr/local/bin/python3.12
)

PY=""
for cand in "${CANDIDATES[@]}"; do
  if command -v "$cand" >/dev/null 2>&1 || [ -x "$cand" ]; then
    if "$cand" -c 'import os, sysconfig; h=sysconfig.get_config_var("INCLUDEPY"); raise SystemExit(0 if h and os.path.exists(os.path.join(h, "Python.h")) else 1)' 2>/dev/null; then
      PY="$cand"
      break
    fi
  fi
done

if [ -z "$PY" ]; then
  echo "build_ext: 未找到带 Python.h 的 CPython（可设置 PYTHON=/path/to/python3.12）" >&2
  exit 1
fi

INC="$("$PY" -c 'import sysconfig; print(sysconfig.get_config_var("INCLUDEPY"))')"
SUF="$("$PY" -c 'import sysconfig; print(sysconfig.get_config_var("EXT_SUFFIX"))')"
OUT="$DIR/_gradmerge$SUF"

echo "build_ext: interpreter=$PY"
echo "build_ext: include=$INC"
echo "build_ext: output=$OUT"

gcc -O3 -std=c11 -Wall -Wextra -fPIC -shared \
  -I"$INC" \
  "$DIR/_gradmerge.c" \
  -o "$OUT" \
  -lm

echo "build_ext: OK -> $OUT"
