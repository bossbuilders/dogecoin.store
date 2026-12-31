//! Transactions Dogecoin Core has seen but no block holds yet, so a wallet sees a payment (and its own change) right
//! away, as it would from a block explorer. Read from Core every few seconds; never written anywhere.
use crate::addrs::{addr_of, Addr};
use crate::chain::{hash_from_hex, parse_tx, Hash, Tx};
use crate::rpc::{Conf, Rpc, J};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const MAX_TXS: usize = 50_000;

pub struct MemTx {
    pub tx: Tx,
    pub outs: Vec<(Option<Addr>, u64)>, // each output's address and amount
    pub seen: u64,
}

#[derive(Default)]
pub struct Mempool {
    pub txs: Mutex<HashMap<Hash, MemTx>>,
    pub ok: AtomicBool,     // the last look at Core worked
    pub updated: AtomicU64, // when (Unix seconds)
}

fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

impl Mempool {
    /// Fresh enough to answer with: looked at Core successfully in the last 30 seconds.
    pub fn fresh(&self) -> bool {
        self.ok.load(Ordering::Relaxed) && now().saturating_sub(self.updated.load(Ordering::Relaxed)) <= 30
    }

    fn refresh(&self, rpc: &mut Rpc) -> Result<(), String> {
        let ids = match rpc.call("getrawmempool", "[]").map_err(|e| e.to_string())? {
            J::Arr(v) => v.iter().filter_map(|x| x.str().and_then(|s| hash_from_hex(s).ok())).collect::<Vec<Hash>>(),
            _ => return Err("odd getrawmempool answer".into()),
        };
        let known: Vec<Hash> = self.txs.lock().unwrap().keys().copied().collect();
        let mut new = vec![];
        for id in ids.iter().filter(|i| !known.contains(i)).take(MAX_TXS) {
            match rpc.raw_tx(id) {
                Ok(raw) => {
                    let tx = parse_tx(&raw)?;
                    if tx.txid != *id {
                        return Err("Dogecoin Core sent a different transaction".into());
                    }
                    let outs = tx.outs.iter().map(|o| (addr_of(&raw[o.script.0..o.script.1]), o.value)).collect();
                    new.push((*id, MemTx { tx, outs, seen: now() }));
                }
                Err(_) => continue, // mined or dropped since the list was made
            }
        }
        let mut m = self.txs.lock().unwrap();
        let keep: std::collections::HashSet<Hash> = ids.into_iter().collect();
        m.retain(|k, _| keep.contains(k));
        for (k, v) in new {
            if m.len() < MAX_TXS {
                m.insert(k, v);
            }
        }
        Ok(())
    }

    pub fn follow(self: Arc<Self>, conf: Conf, every: Duration) {
        let mut rpc = Rpc::new(&conf);
        loop {
            match self.refresh(&mut rpc) {
                Ok(()) => {
                    self.updated.store(now(), Ordering::Relaxed);
                    self.ok.store(true, Ordering::Relaxed);
                }
                Err(_) => self.ok.store(false, Ordering::Relaxed),
            }
            std::thread::sleep(every);
        }
    }
}
