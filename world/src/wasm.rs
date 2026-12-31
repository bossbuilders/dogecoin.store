//! The browser build: the same engine, called from JavaScript without any glue library.
//!   const p = alloc(n)          write UTF-8 bytes into memory at p
//!   const r = run(g, gl, b, bl, k, kl)   genesis, blocks, and an optional key ("" = summary)
//!   result: out_ptr(), out_len()  read the JSON answer

static mut OUT: Vec<u8> = Vec::new();

#[no_mangle]
pub extern "C" fn alloc(n: usize) -> *mut u8 {
    let mut v = Vec::<u8>::with_capacity(n);
    let p = v.as_mut_ptr();
    std::mem::forget(v);
    p
}

unsafe fn text<'a>(p: *const u8, n: usize) -> &'a str {
    std::str::from_utf8(std::slice::from_raw_parts(p, n)).unwrap_or("")
}

#[no_mangle]
pub unsafe extern "C" fn run(g: *const u8, gl: usize, b: *const u8, bl: usize, k: *const u8, kl: usize) -> i32 {
    let (genesis, blocks, key) = (text(g, gl), text(b, bl), text(k, kl));
    let (code, out) = match crate::engine::replay(genesis, blocks) {
        Ok(w) if key.is_empty() => (0, crate::report::summary(&w)),
        Ok(w) => (0, crate::report::get(&w, key)),
        Err(e) => (1, format!("{{\"error\":{:?}}}", e)),
    };
    OUT = out.into_bytes();
    code
}

#[no_mangle]
pub unsafe extern "C" fn out_ptr() -> *const u8 {
    (*std::ptr::addr_of!(OUT)).as_ptr()
}

#[no_mangle]
pub unsafe extern "C" fn out_len() -> usize {
    (*std::ptr::addr_of!(OUT)).len()
}
