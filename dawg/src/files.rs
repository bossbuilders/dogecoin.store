//! Reads blocks straight from Dogecoin Core's own files, which is far quicker than asking Core for each one while it's busy.
//!
//! Core still decides which blocks count: it names the newest one, and ÐAWG follows the links back from there. Every block is
//! checked against its hash as it's read, so a half-written or damaged file is noticed. The files are only ever read.
use crate::chain::{dsha, hex_rev, Hash};
use std::collections::HashMap;
use std::fs::File;
use std::io::ErrorKind;
use std::os::unix::fs::FileExt;
use std::path::{Path, PathBuf};
use std::time::Instant;

const MARK: [u8; 4] = [0xc0; 4]; // starts every block in a mainnet file
const MAX_BLOCK: u32 = 8 << 20;
const DAYS_BEFORE: u32 = 3 * 86_400; // Core saves blocks slightly out of order; start this much earlier

#[derive(Clone, Copy)]
pub struct Spot {
    pub hash: Hash,
    pub file: u32,
    pub pos: u64,
    pub len: u32,
}

pub struct Files {
    dir: PathBuf,
    /// Every block seen so far → (the one before it, where it is)
    seen: HashMap<Hash, (Hash, u32, u64, u32)>,
    /// Where to carry on: file number and position. None until the first look.
    next: Option<(u32, u64)>,
}

pub fn name(dir: &Path, n: u32) -> PathBuf {
    dir.join(format!("blk{n:05}.dat"))
}

/// Up to `buf.len()` bytes at a position; fewer at the end of the file.
pub fn read_at(f: &File, mut buf: &mut [u8], mut pos: u64) -> std::io::Result<usize> {
    let mut got = 0;
    while !buf.is_empty() {
        match f.read_at(buf, pos) {
            Ok(0) => break,
            Ok(n) => {
                buf = &mut buf[n..];
                pos += n as u64;
                got += n;
            }
            Err(e) if e.kind() == ErrorKind::Interrupted => {}
            Err(e) => return Err(e),
        }
    }
    Ok(got)
}

/// The block at a position: (its hash, the one before, its time, its length). None where the written part ends.
pub fn head(f: &File, pos: u64) -> std::io::Result<Option<(Hash, Hash, u32, u32)>> {
    let mut b = [0; 88];
    if read_at(f, &mut b, pos)? < 88 || b[..4] != MARK {
        return Ok(None);
    }
    let len = u32::from_le_bytes(b[4..8].try_into().unwrap());
    if !(81..=MAX_BLOCK).contains(&len) {
        return Ok(None);
    }
    let time = u32::from_le_bytes(b[76..80].try_into().unwrap());
    Ok(Some((dsha(&b[8..88]), b[12..44].try_into().unwrap(), time, len)))
}

impl Files {
    /// None if Core's block files aren't where they should be.
    pub fn open(dir: &Path) -> Option<Files> {
        name(dir, 0).is_file().then(|| Files { dir: dir.into(), seen: HashMap::new(), next: None })
    }
    pub fn path(&self, n: u32) -> PathBuf {
        name(&self.dir, n)
    }

    /// The first file worth reading for blocks from `time` on.
    fn start(&self, time: u32) -> Result<u32, String> {
        let mut best = 0;
        for n in 0.. {
            let Ok(f) = File::open(self.path(n)) else { break };
            match head(&f, 0).map_err(|e| e.to_string())? {
                Some((_, _, t, _)) if t < time.saturating_sub(DAYS_BEFORE) => best = n,
                Some(_) => {}
                None => break,
            }
        }
        Ok(best)
    }

    /// Notes where every block is, carrying on from last time.
    fn scan(&mut self, log: &dyn Fn(&str)) -> Result<(), String> {
        let (mut n, mut pos) = self.next.unwrap_or((0, 0));
        let mut told = Instant::now();
        loop {
            let f = match File::open(self.path(n)) {
                Ok(f) => f,
                Err(e) if e.kind() == ErrorKind::NotFound => break,
                Err(e) => return Err(format!("can't read {}: {e}", self.path(n).display())),
            };
            while let Some((hash, prev, _, len)) = head(&f, pos).map_err(|e| format!("can't read {}: {e}", self.path(n).display()))? {
                self.seen.insert(hash, (prev, n, pos + 8, len));
                pos += 8 + len as u64;
                if told.elapsed().as_secs() >= 15 {
                    log(&format!("finding blocks on disk: {} so far, file {n}", self.seen.len()));
                    told = Instant::now();
                }
            }
            self.next = Some((n, pos));
            // Core only moves on to the next file when this one is full.
            if !self.path(n + 1).is_file() {
                break;
            }
            (n, pos) = (n + 1, 0);
        }
        Ok(())
    }

    /// Where the blocks after `have` are, in order, up to `tip`. `have` is the last block ÐAWG has read (or the one before the
    /// first it needs), and `time` is when that block was made. None if the files don't lead from one to the other.
    pub fn route(&mut self, have: &Hash, time: u32, tip: &Hash, count: u32, log: &dyn Fn(&str)) -> Result<Option<Vec<Spot>>, String> {
        if self.next.is_none() {
            self.next = Some((self.start(time)?, 0));
        }
        self.scan(log)?;
        let mut v = Vec::with_capacity(count as usize);
        let mut at = *tip;
        while at != *have {
            let Some((prev, file, pos, len)) = self.seen.get(&at) else {
                log(&format!("block {} isn't in Core's files yet", hex_rev(&at)));
                return Ok(None);
            };
            if v.len() == count as usize {
                return Ok(None); // a different branch: the usual way sorts that out
            }
            v.push(Spot { hash: at, file: *file, pos: *pos, len: *len });
            at = *prev;
        }
        v.reverse();
        Ok((v.len() == count as usize).then_some(v))
    }
}

/// One helper's reader; keeps the current file open between blocks.
pub struct Reader {
    dir: PathBuf,
    open: Option<(u32, File)>,
}

impl Reader {
    pub fn new(f: &Files) -> Reader {
        Reader { dir: f.dir.clone(), open: None }
    }
    pub fn block(&mut self, s: &Spot) -> Result<Vec<u8>, String> {
        if self.open.as_ref().is_none_or(|(n, _)| *n != s.file) {
            let p = name(&self.dir, s.file);
            self.open = Some((s.file, File::open(&p).map_err(|e| format!("can't read {}: {e}", p.display()))?));
        }
        let mut b = vec![0; s.len as usize];
        let got = read_at(&self.open.as_ref().unwrap().1, &mut b, s.pos).map_err(|e| format!("can't read Core's block files: {e}"))?;
        if got < b.len() { Err("a block in Core's files is cut short".into()) } else { Ok(b) }
    }
}
