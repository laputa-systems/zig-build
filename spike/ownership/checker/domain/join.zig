//! Joins of alternative states: the reference's merge_states, merge_into,
//! join_status and reference_slots, widen_loop, and the generation renaming
//! of normalize and rename_state. Every map keeps the reference's dict
//! insertion order where the reference's code fixes one; where it iterates a
//! set, the result does not depend on the order.

const std = @import("std");
const Allocator = std.mem.Allocator;

const value_ = @import("value.zig");
const Value = value_.Value;
const Inst = value_.Inst;
const RegionId = value_.RegionId;
const LocationId = value_.LocationId;
const TextId = value_.TextId;
const Token = value_.Token;
const Place = value_.Place;
const Step = value_.Step;
const SiteKey = value_.SiteKey;
const Tables = value_.Tables;
const state_ = @import("state.zig");
const State = state_.State;

/// The generation every site is renamed to by normalize: the reference's
/// CURRENT.
pub const current_generation = 2;

pub const Join = struct {
    tables: *Tables,
    /// Owns every state, map and value the join builds.
    arena: Allocator,

    /// The reference's merge_states: a clone of the first state with every
    /// other state merged into it in order, the status of join_status, and
    /// the union of the results. The merged state keeps the control flow the
    /// states share, so alternatives that branch out of a block still skip
    /// the code up to its end. Asserts states is not empty and that every
    /// state has the first one's flow; joins group states by flow.
    pub fn mergeStates(j: Join, states: []const *State, site: TextId) Allocator.Error!*State {
        std.debug.assert(states.len != 0);
        for (states[1..]) |other| std.debug.assert(std.meta.eql(other.flow, states[0].flow));
        const joined = try j.joinStatus(states);
        const merged = try states[0].clone(j.arena);
        for (states[1..]) |other| try j.mergeInto(merged, other);
        merged.status = joined.status;
        merged.uncertain = joined.uncertain;
        const results = try j.arena.alloc(*const Value, states.len);
        for (results, states) |*slot, state| slot.* = state.result;
        merged.result = try value_.join(j.arena, results);
        merged.merges = .empty;
        for (states) |state| {
            for (state.merges.keys()) |merge| try merged.merges.put(j.arena, merge, {});
        }
        try merged.merges.put(j.arena, site, {});
        return merged;
    }

    /// The reference's merge_into for the state fields the port carries.
    pub fn mergeInto(j: Join, target: *State, other: *const State) Allocator.Error!void {
        const arena = j.arena;
        for (target.memory.keys(), target.memory.values()) |place, *left| {
            if (other.memory.get(place)) |right| {
                left.* = try value_.join(arena, &.{ left.*, right });
            } else left.* = try partialWithoutConstant(arena, left.*);
        }
        for (other.memory.keys(), other.memory.values()) |place, right| {
            if (target.memory.contains(place)) continue;
            try target.memory.put(arena, place, try partialWithoutConstant(arena, right));
        }
        for (other.kind.keys(), other.kind.values()) |region, kind| try target.kind.put(arena, region, kind);
        for (other.generation.keys(), other.generation.values()) |site, count| {
            const entry = try target.generation.getOrPut(arena, site);
            entry.value_ptr.* = if (entry.found_existing) @max(entry.value_ptr.*, count) else count;
        }
        for (other.status.keys(), other.status.values()) |region, at| try target.status.put(arena, region, at);
        for (other.uncertain.keys()) |region| try target.uncertain.put(arena, region, {});
        for (other.suspended.keys(), other.suspended.values()) |token, suspension| {
            if (target.suspended.get(token)) |existing| {
                if (existing.certainty != suspension.certainty) {
                    try target.suspended.put(arena, token, .{ .certainty = .possible, .at = suspension.at });
                    continue;
                }
            }
            try target.suspended.put(arena, token, suspension);
        }
        for (other.env.keys(), other.env.values()) |ref, v| {
            if (target.env.getPtr(ref)) |slot| {
                slot.* = try value_.join(arena, &.{ slot.*, v });
            } else try target.env.put(arena, ref, v);
        }
        for (other.byte_regions.keys()) |region| try target.byte_regions.put(arena, region, {});
        intersectFacts(&target.assumptions, &other.assumptions);
        if (target.callers.len == other.callers.len) {
            for (target.callers, other.callers) |*frame, theirs| {
                for (theirs.env.keys(), theirs.env.values()) |ref, v| {
                    if (frame.env.getPtr(ref)) |slot| {
                        slot.* = try value_.join(arena, &.{ slot.*, v });
                    } else try frame.env.put(arena, ref, v);
                }
                intersectFacts(&frame.assumptions, &theirs.assumptions);
            }
        } else target.callers = &.{};
    }

    pub const Status = struct {
        status: std.AutoArrayHashMapUnmanaged(RegionId, LocationId) = .empty,
        uncertain: std.AutoArrayHashMapUnmanaged(RegionId, void) = .empty,
    };

    /// The reference's join_status: a region dead in some states stays dead
    /// at the earliest location; it becomes uncertain when a state where it is
    /// live still references it, and is dropped when none does.
    pub fn joinStatus(j: Join, states: []const *State) Allocator.Error!Status {
        const arena = j.arena;
        var out: Status = .{};
        var dead_regions: std.AutoArrayHashMapUnmanaged(RegionId, void) = .empty;
        for (states) |state| {
            for (state.status.keys()) |region| try dead_regions.put(arena, region, {});
        }
        if (dead_regions.count() == 0) return out;
        const references = try arena.alloc(References, states.len);
        for (references, states) |*slot, state| slot.* = try j.referenceSlots(state);

        const Named = struct { region: RegionId, name: []const u8 };
        const named = try arena.alloc(Named, dead_regions.count());
        for (named, dead_regions.keys()) |*slot, region| slot.* = .{ .region = region, .name = try j.tables.renderRegionAlloc(arena, region) };
        std.mem.sort(Named, named, {}, struct {
            fn lessThan(_: void, a: Named, b: Named) bool {
                return std.mem.order(u8, a.name, b.name) == .lt;
            }
        }.lessThan);

        var dead: std.ArrayList(usize) = .empty;
        for (named) |item| {
            const region = item.region;
            dead.clearRetainingCapacity();
            for (states, 0..) |state, index| {
                if (state.status.contains(region)) try dead.append(arena, index);
            }
            if (dead.items.len < states.len) {
                var slots: std.ArrayList(Slot) = .empty;
                for (references) |reference| {
                    if (reference.aliases.get(region)) |aliased| try slots.appendSlice(arena, aliased.items);
                }
                var reachable = false;
                for (dead.items) |index| {
                    const reference = references[index];
                    if (reference.aliases.contains(region)) {
                        reachable = true;
                        break;
                    }
                    for (slots.items) |slot| {
                        for (reference.opaque_slots.items) |hidden| {
                            if (opaqueCovers(slot, hidden)) {
                                reachable = true;
                                break;
                            }
                        }
                        if (reachable) break;
                    }
                    if (reachable) break;
                }
                if (!reachable) continue;
                try out.uncertain.put(arena, region, {});
            }
            for (dead.items) |index| {
                if (states[index].uncertain.contains(region)) try out.uncertain.put(arena, region, {});
            }
            var earliest = states[dead.items[0]].status.get(region).?;
            for (dead.items[1..]) |index| {
                const at = states[index].status.get(region).?;
                if (j.tables.locationOrder(at, earliest) == .lt) earliest = at;
            }
            try out.status.put(arena, region, earliest);
        }
        return out;
    }

    /// A place that holds a value, as the reference's ReferenceSlot tuple:
    /// ("memory", REGION, STEP...), ("ssa", REF), ("caller", INDEX, REF) or
    /// ("result",), each
    /// followed by a ("field", INDEX) step per nested field.
    pub const Slot = []const SlotItem;

    pub const SlotItem = union(enum) {
        memory,
        ssa,
        result,
        caller: usize,
        region: RegionId,
        ref: Inst,
        step: Step,

        fn eql(a: SlotItem, b: SlotItem) bool {
            if (std.meta.activeTag(a) != std.meta.activeTag(b)) return false;
            return switch (a) {
                .memory, .ssa, .result => true,
                .caller => |index| index == b.caller,
                .region => |region| region == b.region,
                .ref => |ref| ref == b.ref,
                .step => |step| step.eql(b.step),
            };
        }
    };

    pub const References = struct {
        aliases: std.AutoArrayHashMapUnmanaged(RegionId, std.ArrayList(Slot)) = .empty,
        opaque_slots: std.ArrayList(Slot) = .empty,
    };

    /// The reference's reference_slots: the slots that hold a token of each
    /// region not carried by a field, and the slots whose content is unknown.
    pub fn referenceSlots(j: Join, state: *const State) Allocator.Error!References {
        var out: References = .{};
        for (state.memory.keys(), state.memory.values()) |place, v| {
            const path = j.tables.steps(place.path);
            const slot = try j.arena.alloc(SlotItem, path.len + 2);
            slot[0] = .memory;
            slot[1] = .{ .region = place.region };
            for (slot[2..], path) |*item, step| item.* = .{ .step = step };
            try j.visitSlot(&out, v, slot);
        }
        for (state.env.keys(), state.env.values()) |ref, v| {
            const slot = try j.arena.alloc(SlotItem, 2);
            slot[0] = .ssa;
            slot[1] = .{ .ref = ref };
            try j.visitSlot(&out, v, slot);
        }
        for (state.callers, 0..) |frame, index| {
            for (frame.env.keys(), frame.env.values()) |ref, v| {
                const slot = try j.arena.alloc(SlotItem, 2);
                slot[0] = .{ .caller = index };
                slot[1] = .{ .ref = ref };
                try j.visitSlot(&out, v, slot);
            }
        }
        const result_slot = try j.arena.alloc(SlotItem, 1);
        result_slot[0] = .result;
        try j.visitSlot(&out, state.result, result_slot);
        return out;
    }

    fn visitSlot(j: Join, out: *References, v: *const Value, slot: Slot) Allocator.Error!void {
        for (v.tokens) |token| {
            const carried = carried: for (v.fields) |field| {
                for (field.tokens) |other| if (other.eql(token)) break :carried true;
            } else false;
            if (carried) continue;
            const entry = try out.aliases.getOrPut(j.arena, token.region);
            if (!entry.found_existing) entry.value_ptr.* = .empty;
            try entry.value_ptr.append(j.arena, slot);
        }
        if ((v.fields.len == 0 and v.poison) or v.initialization == .partial) try out.opaque_slots.append(j.arena, slot);
        for (v.fields, 0..) |field, index| {
            const nested = try j.arena.alloc(SlotItem, slot.len + 1);
            @memcpy(nested[0..slot.len], slot);
            nested[slot.len] = .{ .step = .{ .kind = .field, .index = .{ .number = @intCast(index) } } };
            try j.visitSlot(out, field, nested);
        }
    }

    /// The reference's widen_loop for the state fields the port carries: a
    /// place that holds differing plain values across the states is
    /// forgotten in each state that holds it.
    pub fn widenLoop(j: Join, states: []const *State) Allocator.Error!void {
        var places: std.AutoArrayHashMapUnmanaged(Place, void) = .empty;
        for (states) |state| {
            for (state.memory.keys()) |place| try places.put(j.arena, place, {});
        }
        var present: std.ArrayList(*const Value) = .empty;
        for (places.keys()) |place| {
            present.clearRetainingCapacity();
            for (states) |state| {
                if (state.memory.get(place)) |v| try present.append(j.arena, v);
            }
            if (present.items.len < 2) continue;
            const plain = for (present.items) |v| {
                if (v.tokens.len != 0 or v.fields.len != 0 or v.poison or v.length != .unknown or
                    v.initialization != .definite or v.exit_kind != .normal) break false;
            } else true;
            if (!plain) continue;
            const differs = for (present.items[1..]) |v| {
                if (!v.eql(present.items[0])) break true;
            } else false;
            if (!differs) continue;
            for (states) |state| {
                if (state.memory.getPtr(place)) |slot| slot.* = &Value.empty;
            }
        }
    }

    /// The reference's normalize: every stack site whose counter is not
    /// current_generation renames its generations so that the counter
    /// becomes current_generation, in the string order of the site names.
    pub fn normalize(j: Join, state: *State) Allocator.Error!void {
        const Entry = struct { site: SiteKey, count: u32, name: []const u8 };
        const entries = try j.arena.alloc(Entry, state.generation.count());
        for (entries, state.generation.keys(), state.generation.values()) |*slot, site, count| {
            slot.* = .{ .site = site, .count = count, .name = try j.siteName(site) };
        }
        std.mem.sort(Entry, entries, {}, struct {
            fn lessThan(_: void, a: Entry, b: Entry) bool {
                return switch (std.mem.order(u8, a.name, b.name)) {
                    .lt => true,
                    .gt => false,
                    .eq => a.count < b.count,
                };
            }
        }.lessThan);
        for (entries) |entry| {
            if (entry.count == current_generation) continue;
            const ordered = try j.generations(state, entry.site);
            const count: i64 = entry.count;
            var step: usize = 0;
            while (step < ordered.len) : (step += 1) {
                const generation = if (entry.count > current_generation) ordered[step] else ordered[ordered.len - 1 - step];
                const renamed: u32 = @intCast(@max(@as(i64, generation) - count + current_generation, 0));
                if (renamed == generation) continue;
                try j.renameRegion(
                    state,
                    try j.tables.region(.{ .stack = .{ .frame = entry.site.frame, .inst = entry.site.inst, .generation = generation } }),
                    try j.tables.region(.{ .stack = .{ .frame = entry.site.frame, .inst = entry.site.inst, .generation = renamed } }),
                );
            }
            state.generation.getPtr(entry.site).?.* = current_generation;
        }
    }

    fn siteName(j: Join, site: SiteKey) Allocator.Error![]const u8 {
        return std.fmt.allocPrint(j.arena, "stack:{s}:{d}", .{ try j.tables.frameAlloc(j.arena, site.frame), site.inst });
    }

    /// The reference's generations: the generations of the site's regions
    /// that the state knows, ascending.
    fn generations(j: Join, state: *const State, site: SiteKey) Allocator.Error![]const u32 {
        var found: std.ArrayList(u32) = .empty;
        for (state.kind.keys()) |region| {
            switch (j.tables.regionKey(region)) {
                .stack => |stack| if (stack.frame == site.frame and stack.inst == site.inst) {
                    if (std.mem.indexOfScalar(u32, found.items, stack.generation) == null) try found.append(j.arena, stack.generation);
                },
                else => {},
            }
        }
        std.mem.sort(u32, found.items, {}, std.sort.asc(u32));
        return found.items;
    }

    /// The reference's rename_region for the state fields the port carries;
    /// a rename onto a region the state already knows merges the two.
    pub fn renameRegion(j: Join, state: *State, old: RegionId, new: RegionId) Allocator.Error!void {
        const arena = j.arena;
        var memory: state_.Memory = .empty;
        for (state.memory.keys(), state.memory.values()) |place, v| {
            const key: Place = .{ .region = if (place.region == old) new else place.region, .path = place.path };
            const renamed = try renameValue(arena, v, old, new);
            if (memory.getPtr(key)) |slot| {
                slot.* = try value_.join(arena, &.{ slot.*, renamed });
            } else try memory.put(arena, key, renamed);
        }
        state.memory = memory;
        for (state.env.values()) |*slot| slot.* = try renameValue(arena, slot.*, old, new);
        for (state.callers) |*frame| {
            for (frame.env.values()) |*slot| slot.* = try renameValue(arena, slot.*, old, new);
        }
        state.result = try renameValue(arena, state.result, old, new);
        const existed = state.kind.contains(new);
        if (state.status.get(old)) |at| {
            if (existed and !state.status.contains(new)) try state.uncertain.put(arena, new, {});
            const entry = try state.status.getOrPut(arena, new);
            if (!entry.found_existing) entry.value_ptr.* = at;
            if (state.uncertain.contains(old)) try state.uncertain.put(arena, new, {});
        } else if (state.status.contains(new)) {
            try state.uncertain.put(arena, new, {});
        }
        _ = state.status.orderedRemove(old);
        _ = state.uncertain.orderedRemove(old);
        if (state.kind.fetchOrderedRemove(old)) |entry| try state.kind.put(arena, new, entry.value);
        var suspended: @TypeOf(state.suspended) = .empty;
        for (state.suspended.keys(), state.suspended.values()) |token, suspension| {
            try suspended.put(arena, renameToken(token, old, new), suspension);
        }
        state.suspended = suspended;
        if (state.byte_regions.orderedRemove(old)) try state.byte_regions.put(arena, new, {});
    }
};

/// The reference's intersect_facts.
fn intersectFacts(target: *state_.Assumptions, other: *const state_.Assumptions) void {
    var index: usize = 0;
    while (index < target.count()) {
        const ref = target.keys()[index];
        const truth = target.values()[index];
        const theirs = other.get(ref);
        if (theirs != null and theirs.? == truth) {
            index += 1;
        } else target.orderedRemoveAt(index);
    }
}

fn partialWithoutConstant(arena: Allocator, v: *const Value) Allocator.Error!*const Value {
    var copy = v.*;
    copy.initialization = .partial;
    copy.constant = .none;
    return value_.make(arena, copy);
}

fn renameToken(token: Token, old: RegionId, new: RegionId) Token {
    var renamed = token;
    if (token.region == old) renamed.region = new;
    return renamed;
}

/// The reference's rename_value.
fn renameValue(arena: Allocator, v: *const Value, old: RegionId, new: RegionId) Allocator.Error!*const Value {
    const origin_renamed = if (v.origin) |origin| origin.region == old else false;
    const token_renamed = for (v.tokens) |token| {
        if (token.region == old) break true;
    } else false;
    if (v.fields.len == 0 and !origin_renamed and !token_renamed) return v;
    var copy = v.*;
    const tokens = try arena.alloc(Token, v.tokens.len);
    for (tokens, v.tokens) |*slot, token| slot.* = renameToken(token, old, new);
    copy.tokens = value_.tokenSet(tokens);
    const fields = try arena.alloc(*const Value, v.fields.len);
    for (fields, v.fields) |*slot, field| slot.* = try renameValue(arena, field, old, new);
    copy.fields = fields;
    if (origin_renamed) copy.origin.?.region = new;
    return value_.make(arena, copy);
}

/// The reference's opaque_covers: whether the slot of an unknown value may
/// hold the referencing slot.
pub fn opaqueCovers(reference: Join.Slot, hidden: Join.Slot) bool {
    if (hidden.len > reference.len) return false;
    for (reference[0..hidden.len], hidden) |known, unknown| {
        if (known.eql(unknown)) continue;
        if (known == .step and unknown == .step and known.step.kind == .elem and unknown.step.kind == .elem and
            (known.step.index == .unknown or unknown.step.index == .unknown)) continue;
        return false;
    }
    return true;
}
