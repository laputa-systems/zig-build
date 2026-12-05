//! The ownership checker library. `facts` is the IR both entries produce;
//! `jsonl` reads it from an export file; `canonical` serializes it for parity
//! with the reference reader.

pub const facts = @import("facts.zig");
pub const jsonl = @import("facts/jsonl.zig");
pub const canonical = @import("canonical.zig");

test {
    _ = @import("facts/json.zig");
    _ = @import("intern.zig");
    _ = @import("facts/jsonl_test.zig");
}
