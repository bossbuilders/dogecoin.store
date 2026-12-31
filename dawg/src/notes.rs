//! ÐAWG's own notes: where on disk every transaction is, so an old coin's amount can be read from Core's block files instead
//! of asking Core, which can take a good part of a second to answer while it's busy.
//!
//! The notes are only a shortcut and are never trusted. A transaction found through them must hash to the id asked for;
//! if it doesn't, or nothing is found, Core is asked as before. So missing, old or damaged notes cost time, not correctness,
//! and blocks the network replaces need no undoing. The folder can be deleted at any time.
//!
//! One helper reads Core's finished block files, nearest first, and writes a sorted list for each. Eight lists of about the same size are
//! merged into one, so there are never many to look through. An entry is 16 bytes: the id's first 8, then the place.
use crate::chain::{hex_rev, parse_block, parse_tx, Hash, Tx};
use crate::files::{head, name, read_at};
use crate::log;
use std::collections::BTreeSet;
use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Write};
use std::os::unix::fs::FileExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const EVERY: usize = 256; // one key in this many is kept in memory, so a lookup reads one 4 KB piece per list
const TOGETHER: usize = 8;
const FIRST_LINE: &str = "dawg-notes 1";
type Entry = (u64, u64);

struct List {
    name: String,
    file: File,
    n: usize,
    keys: Vec<u64>,
}

pub struct Notes {
    dir: PathBuf,
    blocks: PathBuf,
    lists: Mutex<Arc<Vec<Arc<List>>>>,
    /// The block file being read now: files near it are noted first.
    pub near: AtomicU32,
    pub stop: AtomicBool,
}

fn key(id: &Hash) -> u64 {
    u64::from_be_bytes(id[..8].try_into().unwrap())
}

/// File number, position and length in one number. None if it doesn't fit; Core is asked for those.
fn pack(file: u32, pos: u64, len: usize) -> Option<u64> {
    (file < 1 << 16 && pos < 1 << 28 && len < 1 << 20).then_some((file as u64) << 48 | pos << 20 | len as u64)
}

fn unpack(v: u64) -> (u32, u64, usize) {
    ((v >> 48) as u32, v >> 20 & ((1 << 28) - 1), (v & ((1 << 20) - 1)) as usize)
}

fn bytes(e: Entry) -> [u8; 16] {
    let mut b = [0; 16];
    b[..8].copy_from_slice(&e.0.to_be_bytes());
    b[8..].copy_from_slice(&e.1.to_be_bytes());
    b
}

fn entry(b: &[u8]) -> Entry {
    (u64::from_be_bytes(b[..8].try_into().unwrap()), u64::from_be_bytes(b[8..16].try_into().unwrap()))
}

impl List {
    fn open(dir: &Path, name: &str, n: usize) -> Option<List> {
        let file = File::open(dir.join(name)).ok()?;
        let count = n.div_ceil(EVERY);
        if file.metadata().ok()?.len() != (n * 16 + count * 8) as u64 {
            return None;
        }
        let mut b = vec![0; count * 8];
        file.read_exact_at(&mut b, n as u64 * 16).ok()?;
        let keys: Vec<u64> = b.chunks_exact(8).map(|c| u64::from_be_bytes(c.try_into().unwrap())).collect();
        keys.windows(2).all(|w| w[0] <= w[1]).then(|| List { name: name.into(), file, n, keys })
    }
    /// Every place noted under this key.
    fn find(&self, k: u64, out: &mut Vec<u64>) {
        // The piece before the first one starting at or after `k` can hold it too.
        let mut at = self.keys.partition_point(|x| *x < k).saturating_sub(1);
        while at < self.keys.len() && self.keys[at] <= k {
            let n = EVERY.min(self.n - at * EVERY);
            let mut b = [0; EVERY * 16];
            if self.file.read_exact_at(&mut b[..n * 16], (at * EVERY * 16) as u64).is_err() {
                return;
            }
            out.extend(b[..n * 16].chunks_exact(16).map(entry).filter(|e| e.0 == k).map(|e| e.1));
            at += 1;
        }
    }
    fn size_class(&self) -> u32 {
        self.n.max(1).ilog2() / 3
    }
}

/// Writes entries that come in order as a new list.
fn write_list(dir: &Path, name: &str, entries: impl Iterator<Item = std::io::Result<Entry>>) -> std::io::Result<usize> {
    let mut w = BufWriter::with_capacity(1 << 20, File::create(dir.join(name))?);
    let (mut n, mut keys) = (0, vec![]);
    for e in entries {
        let e = e?;
        if n % EVERY == 0 {
            keys.push(e.0);
        }
        w.write_all(&bytes(e))?;
        n += 1;
    }
    for k in keys {
        w.write_all(&k.to_be_bytes())?;
    }
    w.into_inner().map_err(|e| e.into_error())?.sync_all()?;
    Ok(n)
}

/// Several ordered lists as one.
struct Merge(Vec<(Entry, std::io::Take<BufReader<File>>)>);

impl Merge {
    fn pull(r: &mut std::io::Take<BufReader<File>>) -> std::io::Result<Option<Entry>> {
        if r.limit() == 0 {
            return Ok(None);
        }
        let mut b = [0; 16];
        r.read_exact(&mut b)?;
        Ok(Some(entry(&b)))
    }
    fn new(dir: &Path, lists: &[Arc<List>]) -> std::io::Result<Merge> {
        let mut v = vec![];
        for l in lists {
            let mut r = BufReader::with_capacity(1 << 18, File::open(dir.join(&l.name))?).take(l.n as u64 * 16);
            if let Some(e) = Merge::pull(&mut r)? {
                v.push((e, r));
            }
        }
        Ok(Merge(v))
    }
}

impl Iterator for Merge {
    type Item = std::io::Result<Entry>;
    fn next(&mut self) -> Option<Self::Item> {
        let i = (0..self.0.len()).min_by_key(|i| self.0[*i].0)?;
        let e = self.0[i].0;
        match Merge::pull(&mut self.0[i].1) {
            Ok(Some(next)) => self.0[i].0 = next,
            Ok(None) => { self.0.swap_remove(i); }
            Err(x) => return Some(Err(x)),
        }
        Some(Ok(e))
    }
}

/// What's finished: the lists, and which block files are in them.
struct Book {
    done: BTreeSet<u32>,
    next: u64,
}

impl Notes {
    pub fn open(dir: &Path, blocks: &Path) -> Result<(Arc<Notes>, impl FnOnce() + Send), String> {
        std::fs::create_dir_all(dir).map_err(|e| format!("can't make {}: {e}", dir.display()))?;
        let (mut lists, mut book) = (vec![], Book { done: BTreeSet::new(), next: 0 });
        let text = std::fs::read_to_string(dir.join("notes.txt")).unwrap_or_default();
        let from = format!("blocks {}", blocks.display());
        let mut good = text.lines().next() == Some(FIRST_LINE) && text.lines().nth(1) == Some(&from) && text.lines().last() == Some("end");
        for l in text.lines().skip(2).filter(|_| good).collect::<Vec<_>>() {
            let w: Vec<&str> = l.split(' ').collect();
            match w[..] {
                ["file", n] => good &= n.parse().map(|n| book.done.insert(n)).is_ok(),
                ["next", n] => good &= n.parse().map(|n| book.next = n).is_ok(),
                ["list", name, n] => match n.parse().ok().filter(|_| !name.contains('/')).and_then(|n| List::open(dir, name, n)) {
                    Some(l) => lists.push(Arc::new(l)),
                    None => good = false,
                },
                _ => good &= l == "end",
            }
        }
        if !good {
            if !text.is_empty() {
                log("the notes about old coins can't be used, so they're being made again");
            }
            (lists, book) = (vec![], Book { done: BTreeSet::new(), next: 0 });
        }
        // Left over from a sudden stop, or no longer wanted
        for f in std::fs::read_dir(dir).into_iter().flatten().flatten() {
            let n = f.file_name().to_string_lossy().into_owned();
            if n.ends_with(".list") && !lists.iter().any(|l| l.name == n) {
                let _ = std::fs::remove_file(f.path());
            }
        }
        let me = Arc::new(Notes { dir: dir.into(), blocks: blocks.into(), lists: Mutex::new(Arc::new(lists)), near: AtomicU32::new(0), stop: AtomicBool::new(false) });
        let it = me.clone();
        Ok((me, move || it.work(book)))
    }

    /// The transaction with this id, if it's in the notes. Its hash has been checked.
    pub fn tx(&self, id: &Hash) -> Option<Tx> {
        let lists = self.lists.lock().unwrap().clone();
        let mut at = vec![];
        for l in lists.iter() {
            l.find(key(id), &mut at);
            for v in at.drain(..) {
                let (file, pos, len) = unpack(v);
                let mut b = vec![0; len];
                let got = File::open(name(&self.blocks, file)).and_then(|f| read_at(&f, &mut b, pos));
                if got.is_ok_and(|n| n == len) {
                    if let Some(t) = parse_tx(&b).ok().filter(|t| t.txid == *id) {
                        return Some(t);
                    }
                }
            }
        }
        None
    }

    fn work(self: Arc<Notes>, mut book: Book) {
        let (mut last, mut told) = (0, None::<Instant>);
        while !self.stop.load(Ordering::Relaxed) {
            while name(&self.blocks, last + 1).is_file() {
                last += 1;
            }
            // Core only adds to the newest file, so every other one is finished.
            let near = self.near.load(Ordering::Relaxed);
            let todo = |n: &u32| !book.done.contains(n);
            let Some(n) = (0..last.min(near.saturating_add(1))).rev().find(todo).or_else(|| (near.min(last)..last).find(todo)) else {
                if told.take().is_some() {
                    log(&format!("notes about old coins are complete: {} block files, {} MB", book.done.len(), self.size() / 1_000_000));
                }
                std::thread::sleep(Duration::from_secs(1));
                continue;
            };
            match told {
                None => {
                    log("making notes about old coins, so Core needn't be asked for them");
                    told = Some(Instant::now());
                }
                Some(t) if t.elapsed() > Duration::from_secs(300) => {
                    log(&format!("notes about old coins: {} of {last} block files", book.done.len()));
                    told = Some(Instant::now());
                }
                _ => {}
            }
            if let Err(e) = self.add(n, &mut book) {
                log(&format!("can't write notes about old coins: {e}. Asking Core instead; trying again in 10 minutes"));
                for _ in 0..600 {
                    if !self.stop.load(Ordering::Relaxed) {
                        std::thread::sleep(Duration::from_secs(1));
                    }
                }
            }
        }
    }

    fn size(&self) -> u64 {
        self.lists.lock().unwrap().iter().map(|l| l.n as u64 * 16 + l.keys.len() as u64 * 8).sum()
    }

    fn add(&self, n: u32, book: &mut Book) -> std::io::Result<()> {
        let mut v = self.read(n)?;
        v.sort_unstable();
        let mut lists: Vec<Arc<List>> = self.lists.lock().unwrap().to_vec();
        if !v.is_empty() {
            lists.push(self.make(book, v.into_iter().map(Ok))?);
        }
        book.done.insert(n);
        self.save(&lists, book)?;
        while let Some(c) = lists.iter().map(|l| l.size_class()).find(|c| lists.iter().filter(|l| l.size_class() == *c).count() >= TOGETHER) {
            let (join, mut keep): (Vec<_>, Vec<_>) = lists.into_iter().partition(|l| l.size_class() == c);
            keep.push(self.make(book, Merge::new(&self.dir, &join)?)?);
            self.save(&keep, book)?;
            for l in join {
                std::fs::remove_file(self.dir.join(&l.name))?;
            }
            lists = keep;
        }
        Ok(())
    }

    fn make(&self, book: &mut Book, v: impl Iterator<Item = std::io::Result<Entry>>) -> std::io::Result<Arc<List>> {
        let name = format!("{}.list", book.next);
        book.next += 1;
        let n = write_list(&self.dir, &name, v)?;
        List::open(&self.dir, &name, n).map(Arc::new).ok_or_else(|| std::io::Error::other("a list didn't read back"))
    }

    /// Swaps in the new lists. The old summary or the new one is on disk, never half of one.
    fn save(&self, lists: &[Arc<List>], book: &Book) -> std::io::Result<()> {
        let mut t = format!("{FIRST_LINE}\nblocks {}\nnext {}\n", self.blocks.display(), book.next);
        book.done.iter().for_each(|n| t += &format!("file {n}\n"));
        lists.iter().for_each(|l| t += &format!("list {} {}\n", l.name, l.n));
        t += "end\n";
        let new = self.dir.join("notes.new");
        let mut f = File::create(&new)?;
        f.write_all(t.as_bytes())?;
        f.sync_all()?;
        std::fs::rename(new, self.dir.join("notes.txt"))?;
        *self.lists.lock().unwrap() = Arc::new(lists.to_vec());
        Ok(())
    }

    /// Where every transaction in one of Core's files is.
    fn read(&self, n: u32) -> std::io::Result<Vec<Entry>> {
        let f = match File::open(name(&self.blocks, n)) {
            Ok(f) => f,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(vec![]), // pruned away
            Err(e) => return Err(e),
        };
        let (mut v, mut pos) = (vec![], 0);
        while let Some((hash, _, _, len)) = head(&f, pos)? {
            let mut b = vec![0; len as usize];
            if read_at(&f, &mut b, pos + 8)? == b.len() {
                match parse_block(b, &hash) {
                    Ok(b) => v.extend(b.txs.iter().filter_map(|t| Some((key(&t.txid), pack(n, pos + 8 + t.span.0 as u64, t.span.1 - t.span.0)?)))),
                    Err(e) => log(&format!("left block {} out of the notes: {e}", hex_rev(&hash))),
                }
            }
            pos += 8 + len as u64;
            if self.stop.load(Ordering::Relaxed) {
                return Err(std::io::Error::other("stopping"));
            }
        }
        Ok(v)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn places_fit_and_come_back() {
        for (f, p, l) in [(0, 0, 0), (65_535, (1 << 28) - 1, (1 << 20) - 1), (700, 134_217_000, 226)] {
            assert_eq!(unpack(pack(f, p, l).unwrap()), (f, p, l));
        }
        assert!(pack(65_536, 0, 0).is_none() && pack(0, 1 << 28, 0).is_none() && pack(0, 0, 1 << 20).is_none());
    }

    #[test]
    fn finds_everything_in_lists_of_every_size() {
        let dir = std::env::temp_dir().join(format!("dawg-notes-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        for n in [1, 255, 256, 257, 511, 512, 513, 5000] {
            // Two in a row share a key, and one key fills more than a whole piece.
            let mut v: Vec<Entry> = (0..n as u64).map(|i| (if n == 5000 && (1000..1700).contains(&i) { 500_000 } else { i / 2 * 1000 }, i)).collect();
            v.sort_unstable();
            assert_eq!(write_list(&dir, "a.list", v.iter().map(|e| Ok(*e))).unwrap(), n);
            let l = List::open(&dir, "a.list", n).unwrap();
            for k in v.iter().map(|e| e.0).chain([1, 999, u64::MAX]) {
                let (mut got, mut want) = (vec![], v.iter().filter(|e| e.0 == k).map(|e| e.1).collect::<Vec<_>>());
                l.find(k, &mut got);
                got.sort_unstable();
                want.sort_unstable();
                assert_eq!(got, want, "{n} {k}");
            }
            assert!(List::open(&dir, "a.list", n + 1).is_none());
        }
        std::fs::remove_dir_all(dir).unwrap();
    }
}
