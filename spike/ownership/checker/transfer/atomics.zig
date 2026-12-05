//! The atomics family: an atomic load or store moves a value as a plain
//! load or store does, and read-modify-write and compare-exchange are
//! unsupported.

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const State = @import("../domain/state.zig").State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const memory = @import("memory.zig");
const operands_ = @import("operands.zig");
const Operands = operands_.Operands;

pub fn transfer(c: *Checker, state: *State, ops: Operands, tag: facts.AirTag) Error!*const Value {
    switch (tag) {
        .atomic_load => return memory.memoryLoad(c, state, try operands_.get(c, state, ops, 0)),
        .atomic_store_unordered, .atomic_store_monotonic, .atomic_store_release => {
            const pointer = try operands_.get(c, state, ops, 0);
            try memory.memoryStore(c, state, pointer, try operands_.get(c, state, ops, 1), false);
            return &Value.empty;
        },
        .atomic_rmw => try c.unknown("unsupported:atomic_rmw"),
        .cmpxchg_strong => try c.unknown("unsupported:cmpxchg_strong"),
        .cmpxchg_weak => try c.unknown("unsupported:cmpxchg_weak"),
        else => unreachable,
    }
    return &Value.poisoned;
}
