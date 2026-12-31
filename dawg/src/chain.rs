//! Dogecoin blocks and transactions, read from raw bytes. Every read is bounds-checked: bad data is an error, never a guess.

pub type Hash = [u8; 32];

const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01,
    0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
    0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08,
    0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

fn compress(h: &mut [u32; 8], block: &[u8]) {
    let mut w = [0u32; 64];
    for (i, c) in block.chunks_exact(4).enumerate() {
        w[i] = u32::from_be_bytes([c[0], c[1], c[2], c[3]]);
    }
    for i in 16..64 {
        let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
        let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
    }
    let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = *h;
    for i in 0..64 {
        let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
        let t1 = hh.wrapping_add(s1).wrapping_add((e & f) ^ (!e & g)).wrapping_add(K[i]).wrapping_add(w[i]);
        let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
        let t2 = s0.wrapping_add((a & b) ^ (a & c) ^ (b & c));
        hh = g; g = f; f = e; e = d.wrapping_add(t1);
        d = c; c = b; b = a; a = t1.wrapping_add(t2);
    }
    for (x, y) in h.iter_mut().zip([a, b, c, d, e, f, g, hh]) {
        *x = x.wrapping_add(y);
    }
}

pub fn sha256(data: &[u8]) -> Hash {
    let mut h = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    let full = data.chunks_exact(64);
    let rest = full.remainder();
    for b in full {
        compress(&mut h, b);
    }
    let mut last = [0u8; 128];
    last[..rest.len()].copy_from_slice(rest);
    last[rest.len()] = 0x80;
    let n = if rest.len() < 56 { 64 } else { 128 };
    last[n - 8..n].copy_from_slice(&((data.len() as u64) * 8).to_be_bytes());
    for b in last[..n].chunks_exact(64) {
        compress(&mut h, b);
    }
    let mut out = [0u8; 32];
    for (o, v) in out.chunks_exact_mut(4).zip(h) {
        o.copy_from_slice(&v.to_be_bytes());
    }
    out
}

pub fn dsha(data: &[u8]) -> Hash {
    sha256(&sha256(data))
}

/// Hashes are shown in reverse byte order, as everywhere else in Dogecoin.
pub fn hex_rev(h: &Hash) -> String {
    h.iter().rev().map(|b| format!("{b:02x}")).collect()
}

pub fn unhex(s: &str) -> Result<Vec<u8>, String> {
    fn v(c: u8) -> Result<u8, String> {
        match c {
            b'0'..=b'9' => Ok(c - b'0'),
            b'a'..=b'f' => Ok(c - b'a' + 10),
            b'A'..=b'F' => Ok(c - b'A' + 10),
            _ => Err("not hex".into()),
        }
    }
    let b = s.as_bytes();
    if b.len() % 2 != 0 {
        return Err("odd hex".into());
    }
    b.chunks_exact(2).map(|p| Ok(v(p[0])? << 4 | v(p[1])?)).collect()
}

pub fn hash_from_hex(s: &str) -> Result<Hash, String> {
    let mut v = unhex(s)?;
    v.reverse();
    v.try_into().map_err(|_| "not a 32-byte hash".into())
}

pub struct Reader<'a> {
    pub raw: &'a [u8],
    pub pos: usize,
}

impl<'a> Reader<'a> {
    pub fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        let end = self.pos.checked_add(n).filter(|e| *e <= self.raw.len()).ok_or("block data is cut short")?;
        let s = &self.raw[self.pos..end];
        self.pos = end;
        Ok(s)
    }
    fn u32(&mut self) -> Result<u32, String> {
        Ok(u32::from_le_bytes(self.take(4)?.try_into().unwrap()))
    }
    fn u64(&mut self) -> Result<u64, String> {
        Ok(u64::from_le_bytes(self.take(8)?.try_into().unwrap()))
    }
    fn hash(&mut self) -> Result<Hash, String> {
        Ok(self.take(32)?.try_into().unwrap())
    }
    /// A count of things that each take at least `min` bytes, so a false count can't make us reserve memory.
    fn count(&mut self, min: usize) -> Result<usize, String> {
        let n = match self.take(1)?[0] {
            253 => u16::from_le_bytes(self.take(2)?.try_into().unwrap()) as u64,
            254 => self.u32()? as u64,
            255 => self.u64()?,
            n => n as u64,
        };
        if n > ((self.raw.len() - self.pos) / min) as u64 {
            return Err("impossible count in block data".into());
        }
        Ok(n as usize)
    }
}

#[derive(Clone, Debug)]
pub struct TxIn {
    pub prev: Hash,
    pub vout: u32,
    pub script: (usize, usize), // where it sits in the raw bytes
}

#[derive(Clone, Debug)]
pub struct TxOut {
    pub value: u64,
    pub script: (usize, usize),
}

#[derive(Clone, Debug)]
pub struct Tx {
    pub span: (usize, usize), // where it is in the raw block
    pub txid: Hash,
    pub ins: Vec<TxIn>,
    pub outs: Vec<TxOut>,
}

impl Tx {
    pub fn is_coinbase(&self) -> bool {
        self.ins[0].prev == [0; 32] && self.ins[0].vout == u32::MAX
    }
}

pub fn read_tx(r: &mut Reader) -> Result<Tx, String> {
    let start = r.pos;
    r.take(4)?;
    let n = r.count(41)?;
    if n == 0 {
        return Err("transaction without inputs".into());
    }
    let mut ins = Vec::with_capacity(n);
    for _ in 0..n {
        let (prev, vout, len) = (r.hash()?, r.u32()?, r.count(1)?);
        let at = r.pos;
        r.take(len)?;
        r.take(4)?;
        ins.push(TxIn { prev, vout, script: (at, at + len) });
    }
    let n = r.count(9)?;
    let mut outs = Vec::with_capacity(n);
    let mut total = 0u64;
    for _ in 0..n {
        let (value, len) = (r.u64()?, r.count(1)?);
        total = total.checked_add(value).filter(|t| *t <= i64::MAX as u64).ok_or("impossible amount")?;
        let at = r.pos;
        r.take(len)?;
        outs.push(TxOut { value, script: (at, at + len) });
    }
    r.take(4)?;
    Ok(Tx { txid: dsha(&r.raw[start..r.pos]), span: (start, r.pos), ins, outs })
}

pub fn parse_tx(raw: &[u8]) -> Result<Tx, String> {
    let mut r = Reader { raw, pos: 0 };
    let t = read_tx(&mut r)?;
    if r.pos != raw.len() {
        return Err("extra bytes after a transaction".into());
    }
    Ok(t)
}

pub struct Block {
    pub hash: Hash,
    pub prev: Hash,
    pub time: u32,
    pub raw: Vec<u8>,
    pub txs: Vec<Tx>,
}

/// The parent coinbase in merged mining may carry witness data; it is only stepped over.
fn skip_parent_coinbase(r: &mut Reader) -> Result<(), String> {
    r.take(4)?;
    let mut n = r.count(1)?;
    let witness = n == 0;
    if witness {
        if r.take(1)? != [1] {
            return Err("unknown parent transaction".into());
        }
        n = r.count(41)?;
    }
    for _ in 0..n {
        r.take(36)?;
        let l = r.count(1)?;
        r.take(l + 4)?;
    }
    for _ in 0..r.count(9)? {
        r.take(8)?;
        let l = r.count(1)?;
        r.take(l)?;
    }
    if witness {
        for _ in 0..n {
            for _ in 0..r.count(1)? {
                let l = r.count(1)?;
                r.take(l)?;
            }
        }
    }
    r.take(4)?;
    Ok(())
}

/// Reads a block and checks its header hash and that its transactions are exactly the ones the header commits to.
pub fn parse_block(raw: Vec<u8>, want: &Hash) -> Result<Block, String> {
    let mut r = Reader { raw: &raw, pos: 0 };
    let head = r.take(80)?;
    let hash = dsha(head);
    if hash != *want {
        return Err("the block's hash doesn't match".into());
    }
    let version = u32::from_le_bytes(head[..4].try_into().unwrap());
    let prev: Hash = head[4..36].try_into().unwrap();
    let root: Hash = head[36..68].try_into().unwrap();
    let time = u32::from_le_bytes(head[68..72].try_into().unwrap());
    if version & 0x100 != 0 {
        skip_parent_coinbase(&mut r)?;
        r.take(32)?;
        for _ in 0..2 {
            let n = r.count(32)?;
            r.take(32 * n + 4)?;
        }
        r.take(80)?;
    }
    let n = r.count(60)?;
    if n == 0 {
        return Err("empty block".into());
    }
    let mut txs = Vec::with_capacity(n);
    for _ in 0..n {
        txs.push(read_tx(&mut r)?);
    }
    if r.pos != raw.len() {
        return Err("extra bytes after a block".into());
    }
    let mut level: Vec<Hash> = txs.iter().map(|t| t.txid).collect();
    while level.len() > 1 {
        if level.len() % 2 == 1 {
            level.push(*level.last().unwrap());
        }
        level = level.chunks_exact(2).map(|p| dsha(&[p[0], p[1]].concat())).collect();
    }
    if level[0] != root {
        return Err("the block's transactions don't match its header".into());
    }
    if !txs[0].is_coinbase() || txs[1..].iter().any(|t| t.is_coinbase()) {
        return Err("bad coinbase position".into());
    }
    Ok(Block { hash, prev, time, raw, txs })
}

const B58: &[u8] = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";

pub fn base58check(ver: u8, h: &[u8]) -> String {
    let mut d = vec![ver];
    d.extend_from_slice(h);
    let c = dsha(&d);
    d.extend_from_slice(&c[..4]);
    let mut out: Vec<u8> = Vec::new();
    for b in &d {
        let mut carry = *b as u32;
        for o in out.iter_mut() {
            carry += (*o as u32) << 8;
            *o = (carry % 58) as u8;
            carry /= 58;
        }
        while carry > 0 {
            out.push((carry % 58) as u8);
            carry /= 58;
        }
    }
    out.extend(d.iter().take_while(|b| **b == 0).map(|_| 0));
    out.iter().rev().map(|i| B58[*i as usize] as char).collect()
}

/// The address an output pays (ordinary D… and script 9…/A… addresses), or None.
pub fn address(script: &[u8]) -> Option<String> {
    match script {
        [0x76, 0xa9, 20, h @ .., 0x88, 0xac] if h.len() == 20 => Some(base58check(30, h)),
        [0xa9, 20, h @ .., 0x87] if h.len() == 20 => Some(base58check(22, h)),
        _ => None,
    }
}

/// The version and 20 bytes inside an address, if its checksum is right.
pub fn unbase58check(s: &str) -> Option<(u8, Vec<u8>)> {
    let mut n: Vec<u8> = vec![]; // little-endian
    for c in s.bytes() {
        let mut carry = B58.iter().position(|b| *b == c)? as u32;
        for b in n.iter_mut() {
            carry += *b as u32 * 58;
            *b = carry as u8;
            carry >>= 8;
        }
        if carry > 0 {
            n.push(carry as u8);
        }
        if n.len() > 25 {
            return None;
        }
    }
    n.extend(s.bytes().take_while(|c| *c == b'1').map(|_| 0));
    n.reverse();
    (n.len() == 25 && dsha(&n[..21])[..4] == n[21..]).then(|| (n[0], n[1..21].to_vec()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_values() {
        let hex = |b: &[u8]| b.iter().map(|b| format!("{b:02x}")).collect::<String>();
        assert_eq!(hex(&sha256(b"abc")), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        assert_eq!(hex(&sha256(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq")), "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
        for a in ["DGingPxmC8CpXMiZGXun6feyHsPyBvmp2y", "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L"] {
            let (v, h) = unbase58check(a).unwrap();
            assert_eq!(base58check(v, &h), a);
        }
        assert!(unbase58check("DGingPxmC8CpXMiZGXun6feyHsPyBvmp2z").is_none());
        // Dogecoin's first block
        let raw = unhex("010000000000000000000000000000000000000000000000000000000000000000000000696ad20e2dd4365c7459b4a4a5af743d5e92c6da3229e6532cd605f6533f2a5b24a6a152f0ff0f1e678601000101000000010000000000000000000000000000000000000000000000000000000000000000ffffffff1004ffff001d0104084e696e746f6e646fffffffff010058850c020000004341040184710fa689ad5023690c80f3a49c8f13f8d45b8c857fbcbc8bc4a8e4d3eb4b10f4d4604fa08dce601aaf0f470216fe1b51850b4acf21b179c45070ac7b03a9ac00000000").unwrap();
        let id = hash_from_hex("1a91e3dace36e2be3bf030a65679fe821aa1d6ef92e7c9902eb318182c355691").unwrap();
        assert_eq!(parse_block(raw, &id).unwrap().txs.len(), 1);
    }
}
