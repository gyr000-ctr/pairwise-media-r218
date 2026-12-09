/*
 * _gradmerge.c — q25_gradmerge 的 C 加速核心。
 *
 * 单一入口：_gradmerge.merge(shards) -> list[float]
 *   shards = [{"acc": array('d')|Sequence[float], "n": float|int}, ...]
 *   结果[j] = Shewchuk 精确补偿求和(Σ acc_i[j]) / Shewchuk 求和(Σ n_i)
 *
 * 错误编号（ValueError.args[0] 即编号，与 check.py 契约一致）：
 *   40001 样本数 n 为零 / 负数 / NaN / 无穷 / 不可转换
 *   40002 各分片 acc 分量个数不一致
 *   40003 分量含 NaN / 无穷 / 不可转换为有限数
 *   40004 分片数超过 65536
 *
 * 资源纪律：
 *   - 每次调用只分配“结果向量”（PyList + L 个 PyFloat，即回吐值本身）；
 *   - 求和用的 Shewchuk 部分和数组保存在线程本地可复用 scratch 中，
 *     容量只增不减、跨调用复用，稳态下零工作缓冲分配；
 *   - 所有求和状态均为调用栈/线程私有，输入只读，并发调用结果与单线程一致。
 */

#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <math.h>
#include <pthread.h>
#include <stdlib.h>

#define GM_CODE_BAD_N          40001
#define GM_CODE_LEN_MISMATCH   40002
#define GM_CODE_BAD_COMPONENT  40003
#define GM_CODE_TOO_MANY       40004
#define GM_MAX_SHARDS          65536
#define GM_SCRATCH_INIT_CAP    256   /* doubles，初始 2 KiB */

/* ------------------------------------------------------------------ */
/* 线程本地、跨调用复用的 Shewchuk 部分和 scratch                        */
/* ------------------------------------------------------------------ */

typedef struct {
    double *p;        /* Shewchuk 非重叠部分和数组（逻辑长度由调用方持有） */
    Py_ssize_t cap;   /* 已分配容量（double 个数） */
} gm_scratch;

static pthread_key_t g_scratch_key;
static pthread_once_t g_key_once = PTHREAD_ONCE_INIT;
static long g_scratch_growth = 0;   /* 诊断：scratch 增长次数（全局，GIL 下访问） */

static void gm_scratch_destructor(void *ptr)
{
    gm_scratch *s = (gm_scratch *)ptr;
    if (s != NULL) {
        free(s->p);
        free(s);
    }
}

static void gm_scratch_key_init(void)
{
    /* 键创建失败时后续 pthread_getspecific 返回 NULL，gm_tls 会走 OOM 路径 */
    (void)pthread_key_create(&g_scratch_key, gm_scratch_destructor);
}

static gm_scratch *gm_tls_scratch(void)
{
    pthread_once(&g_key_once, gm_scratch_key_init);
    gm_scratch *s = (gm_scratch *)pthread_getspecific(g_scratch_key);
    if (s == NULL) {
        s = (gm_scratch *)calloc(1, sizeof(*s));
        if (s == NULL) {
            return NULL;
        }
        if (pthread_setspecific(g_scratch_key, s) != 0) {
            free(s);
            return NULL;
        }
    }
    return s;
}

/* 保证部分和数组至少能容纳 need 个 double；容量翻倍增长并复用。 */
static int gm_scratch_ensure(gm_scratch *s, Py_ssize_t need)
{
    if (s->cap >= need) {
        return 0;
    }
    Py_ssize_t nc = (s->cap > 0 ? s->cap : GM_SCRATCH_INIT_CAP);
    while (nc < need) {
        nc *= 2;
    }
    double *np = (double *)realloc(s->p, (size_t)nc * sizeof(double));
    if (np == NULL) {
        return -1;
    }
    s->p = np;
    s->cap = nc;
    g_scratch_growth++;
    return 0;
}

/* ------------------------------------------------------------------ */
/* Shewchuk 自适应补偿求和（与 CPython math.fsum 同族算法）             */
/* 对输入 double 的精确有理和做“一次舍入”，抵消极端尺度/近抵消误差。     */
/* ------------------------------------------------------------------ */

/* 把 x 并入部分和数组 p；*n 为逻辑长度（入/出）。成功返回 0。 */
static int gm_sum_add(gm_scratch *s, double x, Py_ssize_t *n)
{
    Py_ssize_t cur = *n;
    if (gm_scratch_ensure(s, cur + 1) != 0) {
        return -1;
    }
    double *p = s->p;
    Py_ssize_t i = 0;

    for (Py_ssize_t j = 0; j < cur; j++) {
        double y = p[j];
        if (fabs(x) < fabs(y)) {
            double t = x;
            x = y;
            y = t;
        }
        /* TwoSum：hi = fl(x+y)，lo = 精确舍入误差 */
        double hi = x + y;
        double lo = y - (hi - x);
        if (lo != 0.0) {
            /* 就地压缩：写入位置 i 始终 <= 当前读位置 j，不破坏未读项 */
            p[i++] = lo;
        }
        x = hi;
    }
    if (x != 0.0) {
        p[i++] = x;
    }
    *n = i;
    return 0;
}

/* 汇总部分和，返回精确总和的最近 double。n 为逻辑长度。 */
static double gm_sum_final(const gm_scratch *s, Py_ssize_t n)
{
    const double *p = s->p;
    if (n <= 0) {
        return 0.0;
    }
    double x = p[--n];
    while (n > 0) {
        x += p[--n];
    }
    return x;
}

/* ------------------------------------------------------------------ */
/* 异常与取值辅助                                                       */
/* ------------------------------------------------------------------ */

/* 抛出 ValueError(code) —— 保证 e.args[0] == code（int）。 */
static PyObject *gm_raise_code(int code)
{
    PyObject *c = PyLong_FromLong((long)code);
    if (c == NULL) {
        return NULL;
    }
    PyObject *exc = PyObject_CallFunctionObjArgs(PyExc_ValueError, c, NULL);
    Py_DECREF(c);
    if (exc == NULL) {
        return NULL;
    }
    PyErr_SetObject(PyExc_ValueError, exc);
    Py_DECREF(exc);
    return NULL;
}

/* 从任意数值对象取 double；失败时已设置 Python 异常。 */
static int gm_as_double(PyObject *obj, double *out)
{
    if (PyFloat_CheckExact(obj)) {
        *out = PyFloat_AS_DOUBLE(obj);
        return 0;
    }
    double d = PyFloat_AsDouble(obj);
    if (d == -1.0 && PyErr_Occurred()) {
        return -1;
    }
    *out = d;
    return 0;
}

/* 取 acc[j] 的 double；优先走 buffer 协议直读 binary64，避免逐元素建 PyFloat。 */
static int gm_component_at(PyObject *acc, Py_ssize_t j, double *out)
{
    Py_buffer buf;
    if (PyObject_GetBuffer(acc, &buf, PyBUF_CONTIG_RO | PyBUF_FORMAT) == 0) {
        if (buf.itemsize == (Py_ssize_t)sizeof(double) &&
            buf.format != NULL &&
            buf.format[0] == 'd' && buf.format[1] == '\0') {
            *out = ((const double *)buf.buf)[j];
            PyBuffer_Release(&buf);
            return 0;
        }
        PyBuffer_Release(&buf);
    } else {
        PyErr_Clear();  /* list/tuple 等不支持 buffer，走序列路径 */
    }

    PyObject *item = PySequence_GetItem(acc, j);
    if (item == NULL) {
        return -1;
    }
    int rc = gm_as_double(item, out);
    Py_DECREF(item);
    return rc;
}

/* 扫描整个 acc 的有限性；命中 NaN/Inf 返回 GM_CODE_BAD_COMPONENT 风格。
 * 返回 0 表示全部有限；返回 -1 表示已通过 gm_raise_code 抛错。 */
static int gm_scan_finite(PyObject *acc, Py_ssize_t L)
{
    Py_buffer buf;
    if (PyObject_GetBuffer(acc, &buf, PyBUF_CONTIG_RO | PyBUF_FORMAT) == 0) {
        if (buf.itemsize == (Py_ssize_t)sizeof(double) &&
            buf.format != NULL &&
            buf.format[0] == 'd' && buf.format[1] == '\0') {
            const double *d = (const double *)buf.buf;
            for (Py_ssize_t k = 0; k < L; k++) {
                if (!isfinite(d[k])) {
                    PyBuffer_Release(&buf);
                    (void)gm_raise_code(GM_CODE_BAD_COMPONENT);
                    return -1;
                }
            }
            PyBuffer_Release(&buf);
            return 0;
        }
        PyBuffer_Release(&buf);
    } else {
        PyErr_Clear();
    }

    for (Py_ssize_t k = 0; k < L; k++) {
        PyObject *item = PySequence_GetItem(acc, k);
        if (item == NULL) {
            return -1;  /* 真实异常已设置 */
        }
        double d;
        int rc = gm_as_double(item, &d);
        Py_DECREF(item);
        if (rc != 0) {
            PyErr_Clear();
            (void)gm_raise_code(GM_CODE_BAD_COMPONENT);
            return -1;
        }
        if (!isfinite(d)) {
            (void)gm_raise_code(GM_CODE_BAD_COMPONENT);
            return -1;
        }
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* 主入口                                                              */
/* ------------------------------------------------------------------ */

static PyObject *
gm_merge(PyObject *self, PyObject *args)
{
    (void)self;  /* METH_VARARGS：模块方法不使用模块对象 */
    PyObject *shards;
    if (!PyArg_ParseTuple(args, "O:merge", &shards)) {
        return NULL;
    }

    Py_ssize_t S = PySequence_Length(shards);
    if (S < 0) {
        return NULL;  /* 非序列：TypeError 原样传播 */
    }
    if (S > GM_MAX_SHARDS) {
        return gm_raise_code(GM_CODE_TOO_MANY);
    }
    if (S == 0) {
        return PyList_New(0);  /* 空分片列表 -> 空结果 */
    }

    gm_scratch *sc = gm_tls_scratch();
    if (sc == NULL) {
        PyErr_NoMemory();
        return NULL;
    }

    Py_ssize_t L = -1;
    Py_ssize_t nn = 0;   /* Σ n 的 Shewchuk 逻辑长度 */

    /* ---- 第一遍：逐条校验 n / 分量长度 / 分量有限性，同时累加 Σn ---- */
    for (Py_ssize_t i = 0; i < S; i++) {
        PyObject *sh = PySequence_GetItem(shards, i);
        if (sh == NULL) {
            return NULL;
        }

        PyObject *nobj = PyMapping_GetItemString(sh, "n");
        if (nobj == NULL) {
            Py_DECREF(sh);
            return NULL;
        }
        double nv;
        if (gm_as_double(nobj, &nv) != 0) {
            PyErr_Clear();
            Py_DECREF(nobj);
            Py_DECREF(sh);
            return gm_raise_code(GM_CODE_BAD_N);
        }
        Py_DECREF(nobj);

        /* 零 / 负数 / NaN / ±Inf 统一编号 40001（契约中样本数类错误同号） */
        if (isnan(nv) || isinf(nv) || nv <= 0.0) {
            Py_DECREF(sh);
            return gm_raise_code(GM_CODE_BAD_N);
        }
        if (gm_sum_add(sc, nv, &nn) != 0) {
            Py_DECREF(sh);
            PyErr_NoMemory();
            return NULL;
        }

        PyObject *acc = PyMapping_GetItemString(sh, "acc");
        if (acc == NULL) {
            Py_DECREF(sh);
            return NULL;
        }
        Py_ssize_t Li = PySequence_Length(acc);
        if (Li < 0) {
            Py_DECREF(acc);
            Py_DECREF(sh);
            return NULL;
        }
        if (L < 0) {
            L = Li;
        } else if (Li != L) {
            Py_DECREF(acc);
            Py_DECREF(sh);
            return gm_raise_code(GM_CODE_LEN_MISMATCH);
        }

        if (gm_scan_finite(acc, Li) != 0) {
            Py_DECREF(acc);
            Py_DECREF(sh);
            return NULL;  /* gm_scan_finite 已设置 ValueError 或真实异常 */
        }

        Py_DECREF(acc);
        Py_DECREF(sh);
    }

    if (L == 0) {
        return PyList_New(0);  /* 所有分片均为零分量 -> 空结果 */
    }

    double tot = gm_sum_final(sc, nn);
    if (!(tot > 0.0) || !isfinite(tot)) {
        /* 理论不可达：所有 n 已校验为正有限值；防御性拒绝 */
        return gm_raise_code(GM_CODE_BAD_N);
    }

    PyObject *out = PyList_New(L);
    if (out == NULL) {
        return NULL;
    }

    /* ---- 第二遍：逐分量做 Shewchuk 求和并除以 Σn ---- */
    for (Py_ssize_t j = 0; j < L; j++) {
        Py_ssize_t cn = 0;
        for (Py_ssize_t i = 0; i < S; i++) {
            /* 常见路径（list[dict]）使用 borrowed 引用，减少引用计数开销 */
            PyObject *sh;
            int sh_borrowed = 0;
            if (PyList_CheckExact(shards)) {
                sh = PyList_GET_ITEM(shards, i);
                sh_borrowed = 1;
            } else {
                sh = PySequence_GetItem(shards, i);
                if (sh == NULL) {
                    Py_DECREF(out);
                    return NULL;
                }
            }

            PyObject *acc;
            int acc_borrowed = 0;
            if (PyDict_CheckExact(sh)) {
                acc = PyDict_GetItemString(sh, "acc");
                if (acc == NULL) {
                    if (!sh_borrowed) {
                        Py_DECREF(sh);
                    }
                    Py_DECREF(out);
                    PyErr_SetString(PyExc_KeyError, "acc");
                    return NULL;
                }
                acc_borrowed = 1;
            } else {
                acc = PyMapping_GetItemString(sh, "acc");
                if (acc == NULL) {
                    if (!sh_borrowed) {
                        Py_DECREF(sh);
                    }
                    Py_DECREF(out);
                    return NULL;
                }
            }

            double a;
            if (gm_component_at(acc, j, &a) != 0) {
                if (!acc_borrowed) {
                    Py_DECREF(acc);
                }
                if (!sh_borrowed) {
                    Py_DECREF(sh);
                }
                Py_DECREF(out);
                return NULL;
            }
            if (gm_sum_add(sc, a, &cn) != 0) {
                if (!acc_borrowed) {
                    Py_DECREF(acc);
                }
                if (!sh_borrowed) {
                    Py_DECREF(sh);
                }
                Py_DECREF(out);
                PyErr_NoMemory();
                return NULL;
            }

            if (!acc_borrowed) {
                Py_DECREF(acc);
            }
            if (!sh_borrowed) {
                Py_DECREF(sh);
            }
        }

        double num = gm_sum_final(sc, cn);
        double val = num / tot;
        PyObject *fv = PyFloat_FromDouble(val);
        if (fv == NULL) {
            Py_DECREF(out);
            return NULL;
        }
        PyList_SET_ITEM(out, j, fv);  /* 窃取 fv 引用 */
    }

    return out;
}

static PyObject *
gm_scratch_allocs(PyObject *self, PyObject *Py_UNUSED(ignored))
{
    (void)self;
    return PyLong_FromLong(g_scratch_growth);
}

static PyMethodDef gm_methods[] = {
    {"merge", gm_merge, METH_VARARGS,
     "Merge gradient shards: result[j] = sum_i acc_i[j] / sum_i n_i."},
    {"scratch_allocs", gm_scratch_allocs, METH_NOARGS,
     "Number of thread-local scratch growth events (diagnostic)."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef gm_module = {
    PyModuleDef_HEAD_INIT,
    "_gradmerge",
    "C acceleration core for q25_gradmerge (single entry: merge).",
    -1,
    gm_methods,
    NULL,
    NULL,
    NULL,
    NULL
};

PyMODINIT_FUNC
PyInit__gradmerge(void)
{
    return PyModule_Create(&gm_module);
}
