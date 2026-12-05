//! The ownership checker library. facts is the IR both entries produce;
//! jsonl reads it from an export file and bundle from a capture bundle;
//! canonical serializes it for parity with the reference reader. value,
//! state and memory are the abstract domain; control checks one root and
//! returns a result.

pub const facts = @import("facts.zig");
pub const jsonl = @import("facts/jsonl.zig");
pub const canonical = @import("canonical.zig");
pub const bundle = @import("bundle.zig");
pub const value = @import("domain/value.zig");
pub const state = @import("domain/state.zig");
pub const memory = @import("domain/memory.zig");
pub const join = @import("domain/join.zig");
pub const result = @import("result.zig");
pub const control = @import("transfer/control.zig");
pub const families = @import("transfer/families.zig");
pub const contracts = @import("contracts/set.zig");

test {
    _ = @import("facts/json.zig");
    _ = @import("intern.zig");
    _ = @import("facts/jsonl_test.zig");
    _ = @import("pyjson.zig");
    _ = @import("transfer/types.zig");
    _ = @import("transfer/control.zig");
    _ = @import("check_test.zig");
    _ = @import("fixture_test.zig");
    _ = @import("domain/join_test.zig");
    _ = @import("contracts/set.zig");
}
