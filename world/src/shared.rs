//! Shared wallets as signers of world actions (docs/protocol/SHARED-WALLETS.md).
//!
//! An action `by` a shared wallet's address (P2SH) carries the wallet's `redeem` script and `sigs`: each member's
//! Dogecoin signed message over the action without `sigs`. It counts when at least M different members signed.
//! The backup key of a wallet that has one can't sign actions: it is only for moving coins after its date.

use crate::hash::{address_of_pub, base58check, hash160};

pub const MAX_KEYS: usize = 15;

/// (M, the members' compressed keys) of a shared-wallet script ÐWallet or OG Wallet makes; None for anything else.
pub fn members(r: &[u8]) -> Option<(usize, Vec<Vec<u8>>)> {
    if r.len() < 37 || r.len() > 520 {
        return None;
    }
    let (start, end) = if r[0] == 0x63 {
        // OP_IF OP_m <keys> OP_n CHECKMULTISIG OP_ELSE <after> CLTV DROP <backup> CHECKSIG OP_ENDIF
        let mut k = 2;
        while k < r.len() && r[k] == 33 {
            k += 34;
        }
        if k + 2 >= r.len() || r[k + 1] != 0xae || r[k + 2] != 0x67 {
            return None;
        }
        let mut o = k + 3;
        let nl = *r.get(o)? as usize;
        if !(1..=5).contains(&nl) {
            return None;
        }
        let num = r.get(o + 1..o + 1 + nl)?;
        if num[nl - 1] == 0 && (nl == 1 || num[nl - 2] & 0x80 == 0) || num[nl - 1] & 0x80 != 0 {
            return None; // not a minimal positive number
        }
        let after = num.iter().rev().fold(0u64, |v, b| v << 8 | *b as u64);
        if after > 0xffff_ffff {
            return None;
        }
        o += 1 + nl;
        if r.get(o..o + 3)? != [0xb1, 0x75, 33] || r.get(o + 36) != Some(&0xac) || r.get(o + 37) != Some(&0x68) || o + 38 != r.len() {
            return None;
        }
        if !crate::secp::is_compressed_point(&r[o + 3..o + 36]) {
            return None;
        }
        (1, k + 2)
    } else {
        (0, r.len())
    };
    let m = r[start].checked_sub(0x50)? as usize;
    let n = r[end - 2].checked_sub(0x50)? as usize;
    if r[end - 1] != 0xae {
        return None;
    }
    let mut keys = Vec::new();
    let mut o = start + 1;
    while o < end - 2 {
        if r[o] != 33 || o + 34 > end - 2 {
            return None;
        }
        let k = r[o + 1..o + 34].to_vec();
        if !crate::secp::is_compressed_point(&k) || keys.contains(&k) {
            return None;
        }
        keys.push(k);
        o += 34;
    }
    if o != end - 2 || keys.len() != n || m < 1 || m > n || n > MAX_KEYS {
        return None;
    }
    if start == 1 {
        let backup = r[r.len() - 35..r.len() - 2].to_vec();
        // wallets with a backup key are new, so their keys are always sorted
        if keys.contains(&backup) || n > 13 || keys.windows(2).any(|w| w[0] > w[1]) {
            return None;
        }
    }
    Some((m, keys))
}

pub fn address(redeem: &[u8]) -> String {
    base58check(22, &hash160(redeem))
}

/// Did at least M members of the shared wallet at `by` sign `message`? sigs: (member key hex, signature).
pub fn signed(by: &str, redeem: &[u8], message: &str, sigs: &[(String, String)]) -> Result<(), String> {
    if address(redeem) != by {
        return Err("redeem script isn't the shared wallet's".into());
    }
    let (m, keys) = members(redeem).ok_or("not a shared-wallet script")?;
    if sigs.len() > MAX_KEYS {
        return Err("too many signatures".into());
    }
    let mut good: Vec<&Vec<u8>> = Vec::new();
    for (pub_hex, sig) in sigs {
        let Some(k) = keys.iter().find(|k| crate::hash::hex(k) == *pub_hex) else {
            return Err("a signature from someone who isn't a member".into());
        };
        if !crate::secp::verify_message(&address_of_pub(k), message, sig) {
            return Err("a member's signature doesn't match".into());
        }
        if !good.contains(&k) {
            good.push(k);
        }
    }
    if good.len() < m {
        return Err(format!("needs {m} members' signatures, has {}", good.len()));
    }
    Ok(())
}
