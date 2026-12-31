//! Dogecoin signed messages: secp256k1 public-key recovery, written out with Rust's standard library only.
//!
//! The engine only ever *checks* signatures (it never signs), so nothing here has to run in constant time. What matters
//! is that every node, on every computer, accepts exactly the same signatures: the same rules as Dogecoin Core's
//! `verifymessage` and ÐWallet's `verifyMessage` (header byte 27–34, compact r‖s, recovery id).

use crate::hash::{address_of_pub, dsha, unbase64};

type U = [u64; 4]; // little-endian 64-bit limbs

const P: U = [0xFFFFFFFEFFFFFC2F, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF];
const CP: U = [0x1000003D1, 0, 0, 0]; // 2^256 - P
const N: U = [0xBFD25E8CD0364141, 0xBAAEDCE6AF48A03B, 0xFFFFFFFFFFFFFFFE, 0xFFFFFFFFFFFFFFFF];
const CN: U = [0x402DA1732FC9BEBF, 0x4551231950B75FC4, 0x1, 0]; // 2^256 - N
const GX: U = [0x59F2815B16F81798, 0x029BFCDB2DCE28D9, 0x55A06295CE870B07, 0x79BE667EF9DCBBAC];
const GY: U = [0x9C47D08FFB10D4B8, 0xFD17B448A6855419, 0x5DA4FBFC0E1108A8, 0x483ADA7726A3C465];
const ZERO: U = [0; 4];
const ONE: U = [1, 0, 0, 0];

fn add(a: &U, b: &U) -> (U, bool) {
    let mut r = [0u64; 4];
    let mut c = 0u128;
    for i in 0..4 {
        let s = a[i] as u128 + b[i] as u128 + c;
        r[i] = s as u64;
        c = s >> 64;
    }
    (r, c != 0)
}

fn sub(a: &U, b: &U) -> (U, bool) {
    let mut r = [0u64; 4];
    let mut borrow = 0i128;
    for i in 0..4 {
        let d = a[i] as i128 - b[i] as i128 - borrow;
        r[i] = d as u64;
        borrow = (d < 0) as i128;
    }
    (r, borrow != 0)
}

fn ge(a: &U, b: &U) -> bool {
    for i in (0..4).rev() {
        if a[i] != b[i] {
            return a[i] > b[i];
        }
    }
    true
}

fn is_zero(a: &U) -> bool {
    a.iter().all(|x| *x == 0)
}

fn mul_wide(a: &U, b: &U) -> [u64; 8] {
    let mut r = [0u64; 8];
    for i in 0..4 {
        let mut c = 0u128;
        for j in 0..4 {
            let t = a[i] as u128 * b[j] as u128 + r[i + j] as u128 + c;
            r[i + j] = t as u64;
            c = t >> 64;
        }
        r[i + 4] = c as u64;
    }
    r
}

/// x mod m, where c = 2^256 - m is small: fold the top half down (hi·2^256 ≡ hi·c) until it fits.
fn reduce(mut x: [u64; 8], m: &U, c: &U) -> U {
    loop {
        let hi: U = [x[4], x[5], x[6], x[7]];
        let mut lo: U = [x[0], x[1], x[2], x[3]];
        if is_zero(&hi) {
            while ge(&lo, m) {
                lo = sub(&lo, m).0;
            }
            return lo;
        }
        let p = mul_wide(&hi, c);
        let mut next = [0u64; 8];
        let mut carry = 0u128;
        for i in 0..8 {
            let s = p[i] as u128 + if i < 4 { lo[i] as u128 } else { 0 } + carry;
            next[i] = s as u64;
            carry = s >> 64;
        }
        x = next;
    }
}

struct Field {
    m: U,
    c: U,
}

impl Field {
    fn mul(&self, a: &U, b: &U) -> U {
        reduce(mul_wide(a, b), &self.m, &self.c)
    }
    fn add(&self, a: &U, b: &U) -> U {
        let (s, carry) = add(a, b);
        if carry {
            add(&s, &self.c).0
        } else if ge(&s, &self.m) {
            sub(&s, &self.m).0
        } else {
            s
        }
    }
    fn sub(&self, a: &U, b: &U) -> U {
        let (d, borrow) = sub(a, b);
        if borrow {
            add(&d, &self.m).0
        } else {
            d
        }
    }
    fn pow(&self, a: &U, e: &U) -> U {
        let mut r = ONE;
        for i in (0..256).rev() {
            r = self.mul(&r, &r);
            if e[i / 64] >> (i % 64) & 1 == 1 {
                r = self.mul(&r, a);
            }
        }
        r
    }
    fn inv(&self, a: &U) -> U {
        self.pow(a, &sub(&self.m, &[2, 0, 0, 0]).0)
    }
}

const FP: Field = Field { m: P, c: CP };
const FN: Field = Field { m: N, c: CN };

#[derive(Clone, Copy)]
struct Jac {
    x: U,
    y: U,
    z: U,
}

const INF: Jac = Jac { x: ONE, y: ONE, z: ZERO };

fn double(p: &Jac) -> Jac {
    if is_zero(&p.z) || is_zero(&p.y) {
        return INF;
    }
    let f = &FP;
    let yy = f.mul(&p.y, &p.y);
    let s = f.mul(&f.mul(&p.x, &yy), &[4, 0, 0, 0]);
    let xx = f.mul(&p.x, &p.x);
    let m = f.add(&f.add(&xx, &xx), &xx);
    let x3 = f.sub(&f.mul(&m, &m), &f.add(&s, &s));
    let y4 = f.mul(&yy, &yy);
    let y3 = f.sub(&f.mul(&m, &f.sub(&s, &x3)), &f.mul(&y4, &[8, 0, 0, 0]));
    let z3 = f.mul(&f.add(&p.y, &p.y), &p.z);
    Jac { x: x3, y: y3, z: z3 }
}

fn add_points(a: &Jac, b: &Jac) -> Jac {
    if is_zero(&a.z) {
        return *b;
    }
    if is_zero(&b.z) {
        return *a;
    }
    let f = &FP;
    let z1z1 = f.mul(&a.z, &a.z);
    let z2z2 = f.mul(&b.z, &b.z);
    let u1 = f.mul(&a.x, &z2z2);
    let u2 = f.mul(&b.x, &z1z1);
    let s1 = f.mul(&f.mul(&a.y, &b.z), &z2z2);
    let s2 = f.mul(&f.mul(&b.y, &a.z), &z1z1);
    if u1 == u2 {
        return if s1 == s2 { double(a) } else { INF };
    }
    let h = f.sub(&u2, &u1);
    let r = f.sub(&s2, &s1);
    let hh = f.mul(&h, &h);
    let hhh = f.mul(&hh, &h);
    let u1hh = f.mul(&u1, &hh);
    let x3 = f.sub(&f.sub(&f.mul(&r, &r), &hhh), &f.add(&u1hh, &u1hh));
    let y3 = f.sub(&f.mul(&r, &f.sub(&u1hh, &x3)), &f.mul(&s1, &hhh));
    let z3 = f.mul(&f.mul(&h, &a.z), &b.z);
    Jac { x: x3, y: y3, z: z3 }
}

fn mul_point(k: &U, p: &Jac) -> Jac {
    let mut r = INF;
    for i in (0..256).rev() {
        r = double(&r);
        if k[i / 64] >> (i % 64) & 1 == 1 {
            r = add_points(&r, p);
        }
    }
    r
}

fn affine(p: &Jac) -> Option<(U, U)> {
    if is_zero(&p.z) {
        return None;
    }
    let zi = FP.inv(&p.z);
    let zi2 = FP.mul(&zi, &zi);
    Some((FP.mul(&p.x, &zi2), FP.mul(&p.y, &FP.mul(&zi2, &zi))))
}

fn from_be(b: &[u8]) -> U {
    let mut r = [0u64; 4];
    for i in 0..4 {
        let mut w = [0u8; 8];
        w.copy_from_slice(&b[24 - 8 * i..32 - 8 * i]);
        r[i] = u64::from_be_bytes(w);
    }
    r
}

fn to_be(a: &U) -> [u8; 32] {
    let mut out = [0u8; 32];
    for i in 0..4 {
        out[24 - 8 * i..32 - 8 * i].copy_from_slice(&a[i].to_be_bytes());
    }
    out
}

/// The public key (serialized as the signer chose: compressed or not) behind a 65-byte compact signature of `z`.
/// Is this a compressed public key of a point on the curve (02/03 + x, with x below p and x^3 + 7 a square)?
pub fn is_compressed_point(k: &[u8]) -> bool {
    if k.len() != 33 || (k[0] != 2 && k[0] != 3) {
        return false;
    }
    let x = from_be(&k[1..33]);
    if ge(&x, &P) {
        return false;
    }
    let alpha = FP.add(&FP.mul(&FP.mul(&x, &x), &x), &[7, 0, 0, 0]);
    let exp = {
        let (p1, _) = add(&P, &ONE);
        [p1[0] >> 2 | p1[1] << 62, p1[1] >> 2 | p1[2] << 62, p1[2] >> 2 | p1[3] << 62, p1[3] >> 2]
    };
    let beta = FP.pow(&alpha, &exp);
    FP.mul(&beta, &beta) == alpha
}

pub fn recover(z: &[u8; 32], sig: &[u8]) -> Option<Vec<u8>> {
    if sig.len() != 65 || !(27..=34).contains(&sig[0]) {
        return None;
    }
    let compressed = sig[0] >= 31;
    let recid = (sig[0] - 27) & 3;
    let r = from_be(&sig[1..33]);
    let s = from_be(&sig[33..65]);
    if is_zero(&r) || is_zero(&s) || ge(&r, &N) || ge(&s, &N) {
        return None;
    }
    let mut x = r;
    if recid & 2 != 0 {
        let (v, carry) = add(&r, &N);
        if carry {
            return None;
        }
        x = v;
    }
    if ge(&x, &P) {
        return None;
    }
    let alpha = FP.add(&FP.mul(&FP.mul(&x, &x), &x), &[7, 0, 0, 0]);
    let exp = {
        let (p1, _) = add(&P, &ONE);
        [p1[0] >> 2 | p1[1] << 62, p1[1] >> 2 | p1[2] << 62, p1[2] >> 2 | p1[3] << 62, p1[3] >> 2]
    };
    let beta = FP.pow(&alpha, &exp);
    if FP.mul(&beta, &beta) != alpha {
        return None;
    }
    let y = if (beta[0] & 1) as u8 == recid & 1 { beta } else { FP.sub(&ZERO, &beta) };
    let mut e = from_be(z);
    if ge(&e, &N) {
        e = sub(&e, &N).0;
    }
    let rinv = FN.inv(&r);
    let u1 = FN.sub(&ZERO, &FN.mul(&e, &rinv));
    let u2 = FN.mul(&s, &rinv);
    let g = Jac { x: GX, y: GY, z: ONE };
    let rp = Jac { x, y, z: ONE };
    let q = add_points(&mul_point(&u1, &g), &mul_point(&u2, &rp));
    let (qx, qy) = affine(&q)?;
    let mut out = vec![];
    if compressed {
        out.push(2 + (qy[0] & 1) as u8);
        out.extend_from_slice(&to_be(&qx));
    } else {
        out.push(4);
        out.extend_from_slice(&to_be(&qx));
        out.extend_from_slice(&to_be(&qy));
    }
    Some(out)
}

fn varint(n: usize, out: &mut Vec<u8>) {
    if n < 0xfd {
        out.push(n as u8);
    } else if n <= 0xffff {
        out.push(0xfd);
        out.extend_from_slice(&(n as u16).to_le_bytes());
    } else {
        out.push(0xfe);
        out.extend_from_slice(&(n as u32).to_le_bytes());
    }
}

/// The hash Dogecoin signs for a message ("Dogecoin Signed Message:\n" prefix, as Dogecoin Core and ÐWallet).
pub fn message_hash(message: &str) -> [u8; 32] {
    let prefix = b"Dogecoin Signed Message:\n";
    let mut d = vec![];
    varint(prefix.len(), &mut d);
    d.extend_from_slice(prefix);
    varint(message.len(), &mut d);
    d.extend_from_slice(message.as_bytes());
    dsha(&d)
}

/// The address that signed `message`, if the base64 signature is valid.
pub fn signer(message: &str, sig_b64: &str) -> Option<String> {
    let sig = unbase64(sig_b64)?;
    recover(&message_hash(message), &sig).map(|p| address_of_pub(&p))
}

pub fn verify_message(address: &str, message: &str, sig_b64: &str) -> bool {
    signer(message, sig_b64).as_deref() == Some(address)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generator_times_one_and_order() {
        let g = Jac { x: GX, y: GY, z: ONE };
        let (x, y) = affine(&mul_point(&ONE, &g)).unwrap();
        assert_eq!((x, y), (GX, GY));
        assert!(affine(&mul_point(&N, &g)).is_none(), "n·G is the point at infinity");
        // 2G, a known value
        let (x2, _) = affine(&double(&g)).unwrap();
        assert_eq!(crate::hash::hex(&to_be(&x2)), "c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5");
        // 3G by adding and by multiplying
        let three = affine(&mul_point(&[3, 0, 0, 0], &g)).unwrap();
        assert_eq!(three, affine(&add_points(&double(&g), &g)).unwrap());
        assert_eq!(crate::hash::hex(&to_be(&three.0)), "f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9");
    }

    #[test]
    fn rejects_bad_signatures() {
        assert!(signer("hi", "").is_none());
        assert!(signer("hi", &"A".repeat(88)).is_none());
    }
}
