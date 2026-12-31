//! A thin, safe layer over the system's SQLite library.
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::ptr;

#[repr(C)]
struct Sqlite3(c_void);
#[repr(C)]
struct Stmt3(c_void);

#[link(name = "sqlite3")]
extern "C" {
    fn sqlite3_open_v2(f: *const c_char, db: *mut *mut Sqlite3, flags: c_int, vfs: *const c_char) -> c_int;
    fn sqlite3_close(db: *mut Sqlite3) -> c_int;
    fn sqlite3_errmsg(db: *mut Sqlite3) -> *const c_char;
    fn sqlite3_exec(db: *mut Sqlite3, sql: *const c_char, cb: *const c_void, a: *mut c_void, e: *mut *mut c_char) -> c_int;
    fn sqlite3_busy_timeout(db: *mut Sqlite3, ms: c_int) -> c_int;
    fn sqlite3_prepare_v2(db: *mut Sqlite3, sql: *const c_char, n: c_int, st: *mut *mut Stmt3, tail: *mut *const c_char) -> c_int;
    fn sqlite3_finalize(st: *mut Stmt3) -> c_int;
    fn sqlite3_reset(st: *mut Stmt3) -> c_int;
    fn sqlite3_step(st: *mut Stmt3) -> c_int;
    fn sqlite3_bind_int64(st: *mut Stmt3, i: c_int, v: i64) -> c_int;
    fn sqlite3_bind_null(st: *mut Stmt3, i: c_int) -> c_int;
    fn sqlite3_bind_blob(st: *mut Stmt3, i: c_int, p: *const c_void, n: c_int, d: isize) -> c_int;
    fn sqlite3_column_int64(st: *mut Stmt3, i: c_int) -> i64;
    fn sqlite3_column_blob(st: *mut Stmt3, i: c_int) -> *const c_void;
    fn sqlite3_column_bytes(st: *mut Stmt3, i: c_int) -> c_int;
}

pub struct Db(*mut Sqlite3);
// Each connection is only ever used by one thread at a time (Rust enforces it: Db is Send but not Sync).
unsafe impl Send for Db {}

pub enum V<'a> {
    I(i64),
    B(&'a [u8]),
    Null,
}

impl Db {
    pub fn open(path: &str, write: bool) -> Result<Db, String> {
        let p = CString::new(path).map_err(|_| "bad path")?;
        let mut db = ptr::null_mut();
        // 0x8000 = one thread at a time per connection
        let flags = 0x8000 | if write { 0x2 | 0x4 } else { 0x1 };
        let rc = unsafe { sqlite3_open_v2(p.as_ptr(), &mut db, flags, ptr::null()) };
        let db = Db(db);
        if rc != 0 {
            return Err(format!("can't open {path}: {}", db.err()));
        }
        unsafe { sqlite3_busy_timeout(db.0, 15000) };
        Ok(db)
    }
    fn err(&self) -> String {
        if self.0.is_null() {
            return "out of memory".into();
        }
        unsafe { CStr::from_ptr(sqlite3_errmsg(self.0)) }.to_string_lossy().into_owned()
    }
    pub fn exec(&self, sql: &str) -> Result<(), String> {
        let s = CString::new(sql).unwrap();
        match unsafe { sqlite3_exec(self.0, s.as_ptr(), ptr::null(), ptr::null_mut(), ptr::null_mut()) } {
            0 => Ok(()),
            _ => Err(format!("database: {}", self.err())),
        }
    }
    pub fn prep(&self, sql: &str) -> Result<Stmt<'_>, String> {
        let s = CString::new(sql).unwrap();
        let mut st = ptr::null_mut();
        match unsafe { sqlite3_prepare_v2(self.0, s.as_ptr(), -1, &mut st, ptr::null_mut()) } {
            0 => Ok(Stmt { st, db: self }),
            _ => Err(format!("database: {}", self.err())),
        }
    }
    /// Runs a query and hands each row to `f`.
    pub fn each(&self, sql: &str, args: &[V], mut f: impl FnMut(&Stmt) -> Result<(), String>) -> Result<(), String> {
        let mut s = self.prep(sql)?;
        s.bind(args)?;
        while s.step()? {
            f(&s)?;
        }
        Ok(())
    }
    pub fn int(&self, sql: &str, args: &[V]) -> Result<Option<i64>, String> {
        let mut s = self.prep(sql)?;
        s.bind(args)?;
        Ok(if s.step()? { Some(s.i(0)) } else { None })
    }
}

impl Drop for Db {
    fn drop(&mut self) {
        unsafe { sqlite3_close(self.0) };
    }
}

pub struct Stmt<'d> {
    st: *mut Stmt3,
    db: &'d Db,
}

impl Stmt<'_> {
    pub fn bind(&mut self, args: &[V]) -> Result<(), String> {
        for (i, a) in args.iter().enumerate() {
            let i = i as c_int + 1;
            let rc = unsafe {
                match a {
                    V::I(v) => sqlite3_bind_int64(self.st, i, *v),
                    // -1: SQLite makes its own copy, so nothing points at our memory afterwards
                    V::B(b) => sqlite3_bind_blob(self.st, i, if b.is_empty() { ptr::NonNull::<u8>::dangling().as_ptr() } else { b.as_ptr() as *mut u8 } as *const c_void, b.len() as c_int, -1),
                    V::Null => sqlite3_bind_null(self.st, i),
                }
            };
            if rc != 0 {
                return Err(format!("database: {}", self.db.err()));
            }
        }
        Ok(())
    }
    /// True when there is a row to read.
    pub fn step(&mut self) -> Result<bool, String> {
        match unsafe { sqlite3_step(self.st) } {
            100 => Ok(true),
            101 => Ok(false),
            _ => Err(format!("database: {}", self.db.err())),
        }
    }
    pub fn run(&mut self, args: &[V]) -> Result<(), String> {
        self.reset();
        self.bind(args)?;
        self.step()?;
        self.reset();
        Ok(())
    }
    pub fn reset(&mut self) {
        unsafe { sqlite3_reset(self.st) };
    }
    pub fn i(&self, c: i32) -> i64 {
        unsafe { sqlite3_column_int64(self.st, c) }
    }
    pub fn b(&self, c: i32) -> Vec<u8> {
        unsafe {
            let p = sqlite3_column_blob(self.st, c) as *const u8;
            let n = sqlite3_column_bytes(self.st, c) as usize;
            if p.is_null() || n == 0 { Vec::new() } else { std::slice::from_raw_parts(p, n).to_vec() }
        }
    }
}

impl Drop for Stmt<'_> {
    fn drop(&mut self) {
        unsafe { sqlite3_finalize(self.st) };
    }
}
