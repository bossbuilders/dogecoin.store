//! ÐWorld Engine: the deterministic DogeWorld simulation. Every Ðnode runs it on the ÐAWG Protocol inscriptions found
//! on Dogecoin and reaches the same state. Phase 1: identities and registries (executives, enterprises, citizens,
//! places), fee checks and state fingerprints.

pub mod engine;
pub mod hash;
pub mod json;
pub mod merkle;
pub mod secp;
pub mod shared;
pub mod report;

#[cfg(not(target_arch = "wasm32"))]
pub mod follow;

#[cfg(target_arch = "wasm32")]
pub mod wasm;
