//! ECDSA on P-256, checking only: the signatures devices make. Rust's standard library only.
//!
//! It never holds a private key, so nothing here has to run in constant time.

type U = [u64; 4]; // little-endian 64-bit limbs

const P: U = [0xffffffffffffffff, 0x00000000ffffffff, 0, 0xffffffff00000001];
const N: U = [0xf3b9cac2fc632551, 0xbce6faada7179e84, 0xffffffffffffffff, 0xffffffff00000000];
const B: U = [0x3bce3c3e27d2604b, 0x651d06b0cc53b0f6, 0xb3ebbd55769886bc, 0x5ac635d8aa3a93e7];
const GX: U = [0xf4a13945d898c296, 0x77037d812deb33a0, 0xf8bce6e563a440f2, 0x6b17d1f2e12c4247];
const GY: U = [0xcbb6406837bf51f5, 0x2bce33576b315ece, 0x8ee7eb4a7c0f9e16, 0x4fe342e2fe1a7f9b];

fn add(a: &U, b: &U) -> (U, bool) {
    let (mut r, mut c) = ([0; 4], 0u128);
    for i in 0..4 {
        c += a[i] as u128 + b[i] as u128;
        r[i] = c as u64;
        c >>= 64;
    }
    (r, c != 0)
}

fn sub(a: &U, b: &U) -> (U, bool) {
    let (mut r, mut borrow) = ([0; 4], false);
    for i in 0..4 {
        let (x, o1) = a[i].overflowing_sub(b[i]);
        let (x, o2) = x.overflowing_sub(borrow as u64);
        r[i] = x;
        borrow = o1 || o2;
    }
    (r, borrow)
}

fn less(a: &U, b: &U) -> bool {
    sub(a, b).1
}

/// Arithmetic modulo m, one of the two primes above.
struct Mod(U);
const FP: Mod = Mod(P);
const FN: Mod = Mod(N);

impl Mod {
    fn add(&self, a: &U, b: &U) -> U {
        let (s, carry) = add(a, b);
        if carry || !less(&s, &self.0) { sub(&s, &self.0).0 } else { s }
    }
    fn sub(&self, a: &U, b: &U) -> U {
        let (d, borrow) = sub(a, b);
        if borrow { add(&d, &self.0).0 } else { d }
    }
    /// -m^-1 mod 2^64, for Montgomery multiplication
    fn k(&self) -> u64 {
        let mut x = 1u64;
        for _ in 0..6 {
            x = x.wrapping_mul(2u64.wrapping_sub(self.0[0].wrapping_mul(x)));
        }
        x.wrapping_neg()
    }
    /// a·b / 2^256 mod m
    fn mont(&self, a: &U, b: &U) -> U {
        let k = self.k();
        let mut t = [0u64; 6];
        for x in a {
            let mut c = 0u128;
            for j in 0..4 {
                c += t[j] as u128 + *x as u128 * b[j] as u128;
                t[j] = c as u64;
                c >>= 64;
            }
            c += t[4] as u128;
            t[4] = c as u64;
            t[5] = (c >> 64) as u64;
            let q = t[0].wrapping_mul(k);
            let mut c = (t[0] as u128 + q as u128 * self.0[0] as u128) >> 64;
            for j in 1..4 {
                c += t[j] as u128 + q as u128 * self.0[j] as u128;
                t[j - 1] = c as u64;
                c >>= 64;
            }
            c += t[4] as u128;
            t[3] = c as u64;
            t[4] = t[5] + (c >> 64) as u64;
        }
        let r = [t[0], t[1], t[2], t[3]];
        if t[4] != 0 || !less(&r, &self.0) { sub(&r, &self.0).0 } else { r }
    }
    /// a·2^256 mod m, the form `mont` works in
    fn enter(&self, a: &U) -> U {
        let mut r = *a;
        for _ in 0..256 {
            r = self.add(&r, &r);
        }
        r
    }
    fn leave(&self, a: &U) -> U {
        self.mont(a, &[1, 0, 0, 0])
    }
    /// 1/a, in and out of Montgomery form (a^(m-2))
    fn inv(&self, a: &U) -> U {
        let e = sub(&self.0, &[2, 0, 0, 0]).0;
        let mut r = self.enter(&[1, 0, 0, 0]);
        for i in (0..256).rev() {
            r = self.mont(&r, &r);
            if e[i / 64] >> (i % 64) & 1 == 1 {
                r = self.mont(&r, a);
            }
        }
        r
    }
}

/// A point, coordinates in Montgomery form. x/z², y/z³; z = 0 is the point at infinity.
#[derive(Clone, Copy)]
struct Point(U, U, U);
const ZERO: U = [0; 4];

fn double(p: &Point) -> Point {
    let f = &FP;
    if p.2 == ZERO || p.1 == ZERO {
        return Point(ZERO, ZERO, ZERO);
    }
    let twice = |a: &U| f.add(a, a);
    let zz = f.mont(&p.2, &p.2);
    let yy = f.mont(&p.1, &p.1);
    let s = twice(&twice(&f.mont(&p.0, &yy)));
    let m = f.mont(&f.sub(&p.0, &zz), &f.add(&p.0, &zz)); // a = -3
    let m = f.add(&twice(&m), &m);
    let x = f.sub(&f.mont(&m, &m), &twice(&s));
    let y = f.sub(&f.mont(&m, &f.sub(&s, &x)), &twice(&twice(&twice(&f.mont(&yy, &yy)))));
    Point(x, y, twice(&f.mont(&p.1, &p.2)))
}

fn plus(a: &Point, b: &Point) -> Point {
    let f = &FP;
    if a.2 == ZERO {
        return *b;
    }
    if b.2 == ZERO {
        return *a;
    }
    let (za, zb) = (f.mont(&a.2, &a.2), f.mont(&b.2, &b.2));
    let (u1, u2) = (f.mont(&a.0, &zb), f.mont(&b.0, &za));
    let (s1, s2) = (f.mont(&f.mont(&a.1, &b.2), &zb), f.mont(&f.mont(&b.1, &a.2), &za));
    let (h, r) = (f.sub(&u2, &u1), f.sub(&s2, &s1));
    if h == ZERO {
        return if r == ZERO { double(a) } else { Point(ZERO, ZERO, ZERO) };
    }
    let hh = f.mont(&h, &h);
    let (hhh, v) = (f.mont(&hh, &h), f.mont(&u1, &hh));
    let x = f.sub(&f.sub(&f.mont(&r, &r), &hhh), &f.add(&v, &v));
    let y = f.sub(&f.mont(&r, &f.sub(&v, &x)), &f.mont(&s1, &hhh));
    Point(x, y, f.mont(&f.mont(&h, &a.2), &b.2))
}

fn times(k: &U, p: &Point) -> Point {
    let mut r = Point(ZERO, ZERO, ZERO);
    for i in (0..256).rev() {
        r = double(&r);
        if k[i / 64] >> (i % 64) & 1 == 1 {
            r = plus(&r, p);
        }
    }
    r
}

fn from_be(b: &[u8]) -> U {
    std::array::from_fn(|i| u64::from_be_bytes(b[24 - 8 * i..32 - 8 * i].try_into().unwrap()))
}

/// A device's public key: a point on the curve.
pub struct Key(Point);

impl Key {
    /// From the 65 bytes browsers export: 4, x, y.
    pub fn new(raw: &[u8]) -> Option<Key> {
        if raw.len() != 65 || raw[0] != 4 {
            return None;
        }
        let (x, y) = (from_be(&raw[1..33]), from_be(&raw[33..]));
        if !less(&x, &P) || !less(&y, &P) {
            return None;
        }
        let f = &FP;
        let (x, y) = (f.enter(&x), f.enter(&y));
        let x3 = f.mont(&f.mont(&x, &x), &x);
        let right = f.add(&f.sub(&x3, &f.add(&f.add(&x, &x), &x)), &f.enter(&B));
        (f.mont(&y, &y) == right).then(|| Key(Point(x, y, f.enter(&[1, 0, 0, 0]))))
    }

    /// Did this device sign the text with this SHA-256? sig is r then s, 32 bytes each.
    pub fn signed(&self, hash: &[u8; 32], sig: &[u8]) -> bool {
        if sig.len() != 64 {
            return false;
        }
        let (r, s) = (from_be(&sig[..32]), from_be(&sig[32..]));
        if r == ZERO || s == ZERO || !less(&r, &N) || !less(&s, &N) {
            return false;
        }
        let mut e = from_be(hash);
        if !less(&e, &N) {
            e = sub(&e, &N).0;
        }
        let w = FN.inv(&FN.enter(&s));
        let (u1, u2) = (FN.mont(&e, &w), FN.mont(&r, &w)); // plain × Montgomery = plain
        let g = Point(FP.enter(&GX), FP.enter(&GY), FP.enter(&[1, 0, 0, 0]));
        let q = plus(&times(&u1, &g), &times(&u2, &self.0));
        if q.2 == ZERO {
            return false;
        }
        let zi = FP.inv(&q.2);
        let mut x = FP.leave(&FP.mont(&q.0, &FP.mont(&zi, &zi)));
        if !less(&x, &N) {
            x = sub(&x, &N).0;
        }
        x == r
    }
}
