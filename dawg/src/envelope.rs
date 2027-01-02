//! What counts as a Doginal. These rules decide who owns what, so they copy the ones every existing Doginals index was
//! built with (ord-dogecoin's "doginals-trac-1.0.2-compat-v1"), including its odd reading of long data pushes.
//! Changing anything here means disagreeing with everyone else.

/// Splits a script into its data pushes. None if it holds anything but pushes.
pub fn pushes(mut b: &[u8]) -> Option<Vec<&[u8]>> {
    const NUM: [u8; 17] = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16];
    let mut out = Vec::new();
    while let Some(&op) = b.first() {
        let (skip, len) = match op {
            0 => (1, 0),
            81..=96 => {
                let n = (op - 80) as usize;
                out.push(&NUM[n..n + 1]);
                b = &b[1..];
                continue;
            }
            1..=75 => (1, op as usize),
            76 => (2, *b.get(1)? as usize),
            // The historical quirk: the length is read one byte early, so it includes the opcode itself.
            77 => (3, (*b.get(1)? as usize) << 8 | op as usize),
            78 => {
                b.get(4)?;
                (5, (b[3] as usize) << 24 | (b[2] as usize) << 16 | (b[1] as usize) << 8 | op as usize)
            }
            _ => return None,
        };
        let end = usize::checked_add(skip, len)?;
        out.push(b.get(skip..end)?);
        b = &b[end..];
    }
    Some(out)
}

fn number(d: &[u8]) -> Option<u64> {
    (d.len() <= 8).then(|| d.iter().rev().fold(0, |n, b| n << 8 | *b as u64))
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Step {
    No,
    /// More parts are still to come.
    More { left: u64, body: u64 },
    Done { body: u64 },
}

/// Takes body parts from `p` while they count down. Returns (parts left, bytes taken, index of the next push).
fn take_parts(p: &[&[u8]], mut i: usize, mut left: u64, mut each: impl FnMut(&[u8])) -> (u64, u64, usize) {
    let mut body = 0;
    while left > 0 && i + 1 < p.len() && number(p[i]) == Some(left - 1) {
        each(p[i + 1]);
        body += p[i + 1].len() as u64;
        left -= 1;
        i += 2;
    }
    (left, body, i)
}

fn step(left: u64, body: u64) -> Step {
    if left == 0 { Step::Done { body } } else { Step::More { left, body } }
}

/// A cheap look before the full read: does this script start by pushing "ord"?
pub fn may_start(script: &[u8]) -> bool {
    script.starts_with(b"\x03ord") || script.starts_with(b"\x4c\x03ord")
}

/// Reads the first script of a Doginal.
pub fn first(script: &[u8]) -> Step {
    first_with(script, |_| {}).map_or(Step::No, |(s, ..)| s)
}

type First<'a> = (Step, &'a [u8], Vec<&'a [u8]>);

fn first_with(script: &[u8], each: impl FnMut(&[u8])) -> Option<First<'_>> {
    if !may_start(script) {
        return None;
    }
    let p = pushes(script)?;
    if p.len() < 3 || p[0] != b"ord" {
        return None;
    }
    let n = number(p[1]).filter(|n| *n > 0)?;
    let (left, body, i) = take_parts(&p, 3, n, each);
    Some((step(left, body), p[2], p[i..].to_vec()))
}

/// Reads the next script of a Doginal that still needs `left` parts.
pub fn next(script: &[u8], left: u64) -> Step {
    next_with(script, left, |_| {}).map_or(Step::No, |(s, _)| s)
}

fn next_with(script: &[u8], left: u64, each: impl FnMut(&[u8])) -> Option<(Step, Vec<&[u8]>)> {
    let p = pushes(script)?;
    if p.len() < 2 || number(p[0])? != left - 1 {
        return None;
    }
    let (left, body, i) = take_parts(&p, 0, left, each);
    Some((step(left, body), p[i..].to_vec()))
}

/// The bytes one script adds to a Doginal: its first, or the next of one that still needs `left` parts.
pub fn part(script: &[u8], left: Option<u64>) -> Vec<u8> {
    let mut b = vec![];
    match left {
        None => drop(first_with(script, |d| b.extend_from_slice(d))),
        Some(n) => drop(next_with(script, n, |d| b.extend_from_slice(d))),
    }
    b
}

pub struct Content {
    pub kind: Vec<u8>,
    pub body: Vec<u8>,
    /// Another Doginal whose content is shown instead: (txid bytes, index).
    pub delegate: Option<([u8; 32], u32)>,
}

fn delegate(rest: &[&[u8]]) -> Option<([u8; 32], u32)> {
    let mut v = None;
    for kv in rest.chunks_exact(2) {
        if kv[0].len() != 1 {
            break;
        }
        if kv[0] == [11] && v.is_none() {
            v = Some(kv[1]);
        }
    }
    let v = v.filter(|v| (32..=36).contains(&v.len()))?;
    let (t, i) = v.split_at(32);
    if i.len() != 4 && i.last() == Some(&0) {
        return None;
    }
    Some((t.try_into().unwrap(), i.iter().rev().fold(0, |n, b| n << 8 | *b as u32)))
}

/// Puts a whole Doginal together from its scripts, in order.
pub fn assemble(scripts: &[&[u8]]) -> Option<Content> {
    let mut body = Vec::new();
    let (mut s, kind, mut rest) = first_with(scripts.first()?, |d| body.extend_from_slice(d))?;
    for sc in &scripts[1..] {
        let Step::More { left, .. } = s else { return None };
        (s, rest) = next_with(sc, left, |d| body.extend_from_slice(d))?;
    }
    matches!(s, Step::Done { .. }).then(|| Content { kind: kind.to_vec(), body, delegate: delegate(&rest) })
}

/// The content type in a Doginal's first script.
pub fn first_kind(script: &[u8]) -> Option<Vec<u8>> {
    first_with(script, |_| {}).map(|(_, k, _)| k.to_vec())
}

/// One step of an ordinary script, with today's correct reading of long pushes. Used for Dunes, not for Doginals.
#[derive(Debug, PartialEq)]
pub enum Std<'a> {
    Push(&'a [u8]),
    Op(u8),
    /// The script ends in the middle of a push.
    Bad,
}

pub fn pushes_std(mut b: &[u8]) -> impl Iterator<Item = Std<'_>> {
    std::iter::from_fn(move || {
        let op = *b.first()?;
        let head = match op {
            0..=75 => Some((1, op as usize)),
            76 => b.get(1).map(|n| (2, *n as usize)),
            77 => b.get(1..3).map(|n| (3, u16::from_le_bytes(n.try_into().unwrap()) as usize)),
            78 => b.get(1..5).map(|n| (5, u32::from_le_bytes(n.try_into().unwrap()) as usize)),
            _ => {
                b = &b[1..];
                return Some(Std::Op(op));
            }
        };
        match head.and_then(|(h, n): (usize, usize)| b.get(h..h.checked_add(n)?).map(|d| (h + n, d))) {
            Some((n, d)) => {
                b = &b[n..];
                Some(Std::Push(d))
            }
            None => {
                b = &[];
                Some(Std::Bad)
            }
        }
    })
}
