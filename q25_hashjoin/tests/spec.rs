//! 性质与门槛验收：单线程顺序执行，含计数分配器、速率倍数、规模降幅、随机批与不变量。

use std::alloc::{GlobalAlloc, Layout, System};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::Instant;

use q25_hashjoin::{
    naive_join, Joiner, ERR_BAD_PAYLOAD, ERR_LEFT_ORDER, ERR_OUT_FULL, ERR_RIGHT_ORDER,
    ERR_TOO_MANY,
};

struct Counting;

static ON: AtomicBool = AtomicBool::new(false);
static ALLOCS: AtomicUsize = AtomicUsize::new(0);
static LIVE: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, l: Layout) -> *mut u8 {
        if ON.load(Ordering::Relaxed) {
            ALLOCS.fetch_add(1, Ordering::Relaxed);
            let live = LIVE.fetch_add(l.size(), Ordering::Relaxed) + l.size();
            PEAK.fetch_max(live, Ordering::Relaxed);
        }
        System.alloc(l)
    }
    unsafe fn dealloc(&self, p: *mut u8, l: Layout) {
        if ON.load(Ordering::Relaxed) {
            LIVE.fetch_sub(l.size(), Ordering::Relaxed);
        }
        System.dealloc(p, l)
    }
    unsafe fn realloc(&self, p: *mut u8, l: Layout, new_size: usize) -> *mut u8 {
        if ON.load(Ordering::Relaxed) {
            ALLOCS.fetch_add(1, Ordering::Relaxed);
            LIVE.fetch_sub(l.size(), Ordering::Relaxed);
            let live = LIVE.fetch_add(new_size, Ordering::Relaxed) + new_size;
            PEAK.fetch_max(live, Ordering::Relaxed);
        }
        System.realloc(p, l, new_size)
    }
}

#[global_allocator]
static ALLOC: Counting = Counting;

struct Rng(u64);

impl Rng {
    fn new(seed: u64) -> Self {
        Rng(seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407))
    }
    fn next(&mut self) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        self.0 >> 11
    }
}

fn corpus(n: usize, seed: u64) -> (Vec<(u32, f64)>, Vec<(u32, f64)>) {
    let mut rng = Rng::new(seed);
    let mut left = Vec::with_capacity(n);
    let mut right = Vec::with_capacity(n);
    for i in 0..n {
        left.push(((i as u32) * 3 + 1, (i as f64) * 0.25 - 3.0));
    }
    for _ in 0..n {
        let k = if rng.next() % 3 != 0 {
            ((rng.next() as usize) % n) as u32 * 3 + 1
        } else {
            (rng.next() as u32) | 1
        };
        right.push((k, rng.next() as f64 / 1e9));
    }
    right.sort_by_key(|r| r.0);
    (left, right)
}

fn reference(left: &[(u32, f64)], right: &[(u32, f64)]) -> Vec<(u32, f64, f64)> {
    let mut want: Vec<(u32, f64, f64)> = Vec::new();
    naive_join(left, right, &mut want);
    want
}

fn pairs_by_formula(left: &[(u32, f64)], right: &[(u32, f64)]) -> usize {
    let mut counts: HashMap<u32, usize> = HashMap::new();
    for r in right {
        *counts.entry(r.0).or_insert(0) += 1;
    }
    let mut total = 0usize;
    for l in left {
        total += *counts.get(&l.0).unwrap_or(&0);
    }
    total
}

fn check_corpus(n: usize, seed: u64) {
    let (left, right) = corpus(n, seed);
    let want = reference(&left, &right);
    let mut got: Vec<(u32, f64, f64)> = Vec::with_capacity(want.len() + 8);
    let mut j = Joiner::with_capacity(n, n);
    let k = j.join(&left, &right, &mut got).expect("join");
    assert_eq!(k, want.len(), "对数不一致");
    assert_eq!(got, want, "顺序或内容与参照不一致");
    for _ in 0..20 {
        got.clear();
        let k2 = j.join(&left, &right, &mut got).expect("join");
        assert_eq!(k2, want.len());
        assert_eq!(got, want);
    }
}

fn check_big(n: usize) {
    let (left, right) = corpus(n, 99);
    let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(n * 4);
    let mut j = Joiner::with_capacity(n, n);
    let k = j.join(&left, &right, &mut out).expect("join");
    assert_eq!(k, pairs_by_formula(&left, &right), "大语料对数不守恒");
    assert_eq!(out.len(), k);
    let mut prev: Option<(u32, usize)> = None;
    for p in out.iter() {
        match prev {
            None => assert!(p.0 == out[0].0),
            Some((key, _)) => assert!(p.0 >= key, "输出未按左表顺序聚合"),
        }
        prev = Some((p.0, 0));
    }
}

fn check_errors() {
    let mut j = Joiner::with_capacity(16, 16);
    let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(64);
    let left = [(1u32, 1.0f64), (4, 2.0), (9, 3.0)];
    let right = [(1u32, 9.0f64), (1, 8.0), (9, 7.0)];
    assert_eq!(j.join(&left, &right, &mut out), Ok(3));
    out.clear();
    // 左表键重复
    assert_eq!(j.join(&[(1, 1.0), (1, 2.0)], &right, &mut out), Err(ERR_LEFT_ORDER));
    // 左表键下降
    assert_eq!(j.join(&[(9, 1.0), (1, 2.0)], &right, &mut out), Err(ERR_LEFT_ORDER));
    // 右表键下降
    out.clear();
    assert_eq!(j.join(&left, &[(9, 1.0), (1, 2.0)], &mut out), Err(ERR_RIGHT_ORDER));
    // 超容量
    out.clear();
    let big = vec![(7u32, 1.0f64); 32];
    assert_eq!(j.join(&big, &right, &mut out), Err(ERR_TOO_MANY));
    // 非有限载荷
    out.clear();
    assert_eq!(j.join(&[(1, f64::NAN)], &right, &mut out), Err(ERR_BAD_PAYLOAD));
    out.clear();
    assert_eq!(j.join(&left, &[(1, f64::INFINITY)], &mut out), Err(ERR_BAD_PAYLOAD));
    // 输出容量不足
    let mut tiny: Vec<(u32, f64, f64)> = Vec::with_capacity(1);
    assert_eq!(j.join(&left, &right, &mut tiny), Err(ERR_OUT_FULL));
    // 出错之后同一实例仍可继续
    out.clear();
    assert_eq!(j.join(&left, &right, &mut out), Ok(3));
    assert_eq!(out, reference(&left, &right));
}

fn check_alloc(n: usize) {
    let (left, right) = corpus(n, 21);
    let mut j = Joiner::with_capacity(n, n);
    let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(n * 4);
    out.clear();
    j.join(&left, &right, &mut out).expect("warm");
    out.clear();
    ALLOCS.store(0, Ordering::Relaxed);
    LIVE.store(0, Ordering::Relaxed);
    PEAK.store(0, Ordering::Relaxed);
    ON.store(true, Ordering::Relaxed);
    let k = j.join(&left, &right, &mut out).expect("join");
    ON.store(false, Ordering::Relaxed);
    let allocs = ALLOCS.load(Ordering::Relaxed);
    let peak = PEAK.load(Ordering::Relaxed);
    assert!(k > 0);
    assert_eq!(allocs, 0, "单次调用堆分配应为 0，实测 {}", allocs);
    assert!(peak <= 4096, "峰值额外占用 {} 字节超过 4096", peak);
}

fn best_rate(n: usize, seed: u64, rounds: usize) -> f64 {
    let (left, right) = corpus(n, seed);
    let mut j = Joiner::with_capacity(n, n);
    let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(n * 5);
    out.clear();
    j.join(&left, &right, &mut out).expect("warm");
    let mut best = 0.0f64;
    for _ in 0..rounds {
        out.clear();
        let t0 = Instant::now();
        let k = j.join(&left, &right, &mut out).expect("join");
        let dt = t0.elapsed().as_secs_f64();
        assert!(k > 0);
        if dt > 0.0 && (n as f64) / dt > best {
            best = (n as f64) / dt;
        }
    }
    best
}

fn check_scale() {
    let small = best_rate(512, 31, 11);
    let large = best_rate(5120, 32, 11);
    println!("scale small={:.0} large={:.0}", small, large);
    assert!(
        large >= 0.9 * small,
        "规模放大 10 倍后吞吐从 {:.0} 降到 {:.0}（降幅 {:.1}%）",
        small,
        large,
        (1.0 - large / small) * 100.0
    );
}

fn check_speed() {
    let n = 4096usize;
    let (left, right) = corpus(n, 41);
    let mut base = f64::MAX;
    for _ in 0..5 {
        let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(n * 4);
        let t0 = Instant::now();
        let k = naive_join(&left, &right, &mut out);
        let dt = t0.elapsed().as_secs_f64();
        assert!(k > 0);
        if dt < base {
            base = dt;
        }
    }
    let mut j = Joiner::with_capacity(n, n);
    let mut mine = f64::MAX;
    for _ in 0..9 {
        let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(n * 4);
        let t0 = Instant::now();
        let k = j.join(&left, &right, &mut out).expect("join");
        let dt = t0.elapsed().as_secs_f64();
        assert!(k > 0);
        if dt < mine {
            mine = dt;
        }
    }
    let speedup = base / mine;
    println!("speedup={:.1}", speedup);
    assert!(
        speedup >= 20.0,
        "相对只读参照的加速比 {:.1} 不足 20 倍（参照 {:.3} ms，实现 {:.3} ms）",
        speedup,
        base * 1e3,
        mine * 1e3
    );
}

fn check_fuzz() {
    let mut rng = Rng::new(424242);
    let mut j = Joiner::with_capacity(64, 64);
    let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(4096);
    for round in 0..2000u32 {
        let nl = (rng.next() % 40) as usize;
        let nr = (rng.next() % 40) as usize;
        let mut left: Vec<(u32, f64)> = Vec::with_capacity(nl);
        let mut right: Vec<(u32, f64)> = Vec::with_capacity(nr);
        for _ in 0..nl {
            let k = (rng.next() % 96) as u32;
            let v = ((rng.next() % 2000) as f64 - 1000.0) / 8.0;
            left.push((k, v));
        }
        for _ in 0..nr {
            let k = (rng.next() % 96) as u32;
            let v = ((rng.next() % 2000) as f64 - 1000.0) / 8.0;
            right.push((k, v));
        }
        out.clear();
        if rng.next() % 2 == 0 {
            left.sort_by_key(|l| l.0);
            left.dedup_by_key(|l| l.0);
        }
        if rng.next() % 2 == 0 {
            right.sort_by_key(|r| r.0);
        }
        match j.join(&left, &right, &mut out) {
            Ok(k) => {
                assert_eq!(k, pairs_by_formula(&left, &right));
                assert_eq!(out.len(), k);
            }
            Err(code) => assert!(
                code == ERR_LEFT_ORDER
                    || code == ERR_RIGHT_ORDER
                    || code == ERR_BAD_PAYLOAD
                    || code == ERR_OUT_FULL
                    || code == ERR_TOO_MANY,
                "未知错误编号 {}",
                code
            ),
        }
        if round % 200 == 0 {
            let (l, r) = corpus(32, round as u64 + 1);
            out.clear();
            let k = j.join(&l, &r, &mut out).expect("join after fuzz");
            assert_eq!(out.len(), k);
        }
    }
}

#[test]
fn spec() {
    check_corpus(1, 1);
    check_corpus(2, 2);
    check_corpus(64, 3);
    check_corpus(1024, 4);
    check_corpus(4096, 5);
    check_big(262144);
    check_errors();
    check_alloc(1024);
    check_speed();
    check_scale();
    check_fuzz();
    println!("spec ok");
}
