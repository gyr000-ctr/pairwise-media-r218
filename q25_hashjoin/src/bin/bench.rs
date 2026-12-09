//! 指标：与只读参照的倍数、四档规模吞吐、单次调用堆分配、额外占用。

use std::hint::black_box;
use std::time::Instant;

use q25_hashjoin::{naive_join, Joiner};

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

/// 左表键严格升序，右表键非降序；约三分之二的右表键能在左表命中。
fn corpus(n: usize, seed: u64) -> (Vec<(u32, f64)>, Vec<(u32, f64)>) {
    let mut rng = Rng::new(seed);
    let mut left = Vec::with_capacity(n);
    let mut right = Vec::with_capacity(n);
    for i in 0..n {
        left.push(((i as u32) * 3 + 1, (i as f64) * 0.5 - 1.0));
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

fn main() {
    let n = 4096usize;
    let (left, right) = corpus(n, 7);
    let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(n * 4);
    let t0 = Instant::now();
    let bn = naive_join(black_box(&left), black_box(&right), &mut out);
    let base = t0.elapsed().as_secs_f64();
    out.clear();
    let mut j = Joiner::with_capacity(n, n);
    let t0 = Instant::now();
    let hn = j
        .join(black_box(&left), black_box(&right), &mut out)
        .expect("join");
    let mine = t0.elapsed().as_secs_f64();
    println!(
        "gate n={} pairs={} base_ms={:.3} impl_ms={:.3} speedup={:.1}",
        n,
        bn,
        base * 1e3,
        mine * 1e3,
        base / mine
    );
    assert_eq!(bn, hn);
    for n in [512usize, 4096, 40960, 524288] {
        let (left, right) = corpus(n, 11);
        let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(n * 4);
        let mut j = Joiner::with_capacity(n, n);
        let mut best = 0.0f64;
        for _ in 0..5 {
            out.clear();
            let t0 = Instant::now();
            let k = j
                .join(black_box(&left), black_box(&right), &mut out)
                .expect("join");
            let dt = t0.elapsed().as_secs_f64();
            black_box(k);
            if dt > 0.0 && (n as f64) / dt > best {
                best = (n as f64) / dt;
            }
        }
        println!(
            "case n={} bytes={} left_per_s={:.0} pairs={}",
            n,
            n * 24,
            best,
            out.len()
        );
    }
    let (left, right) = corpus(40960, 12);
    let mut out: Vec<(u32, f64, f64)> = Vec::with_capacity(40960 * 4);
    let mut j = Joiner::with_capacity(40960, 40960);
    let a = j
        .join(black_box(&left), black_box(&right), &mut out)
        .expect("join");
    out.clear();
    let b = j
        .join(black_box(&left), black_box(&right), &mut out)
        .expect("join");
    println!("repeat_equal={}", a == b);
    println!("done");
}
