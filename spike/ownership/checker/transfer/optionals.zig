//! The optionals family: wrapping and unwrapping pass the operand through,
//! is_null and is_non_null fold in scalar(), and is_non_null_ptr uses its
//! pointer.

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const State = @import("../domain/state.zig").State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const operands_ = @import("operands.zig");
const Operands = operands_.Operands;
const memory = @import("memory.zig");
const scalars = @import("scalars.zig");

pub fn transfer(c: *Checker, state: *State, ops: Operands, tag: facts.AirTag, result_type: ?[]const u8) Error!*const Value {
    switch (tag) {
        .wrap_optional, .optional_payload, .optional_payload_ptr, .optional_payload_ptr_set => {
            if (ops.len() == 0) return c.portMissing(.@"reference-raises");
            return operands_.get(c, state, ops, ops.len() - 1);
        },
        .is_null, .is_non_null => return scalars.scalar(c, state, ops, tag, result_type),
        .is_non_null_ptr => {
            try memory.use(c, state, try operands_.get(c, state, ops, 0), false);
            return &Value.empty;
        },
        else => unreachable,
    }
}
