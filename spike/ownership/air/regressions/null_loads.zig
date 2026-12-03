const Slot = struct { serial: u32, pointer: ?*u32 };

noinline fn present(slot: *Slot) u8 {
    return if (slot.pointer == null) 3 else 7;
}

export fn emptySlot() u8 {
    var slot: Slot = .{ .serial = 1, .pointer = null };
    return present(&slot);
}

export fn occupiedSlot() u8 {
    var element: u32 = 0;
    var slot: Slot = .{ .serial = 1, .pointer = &element };
    return present(&slot);
}
