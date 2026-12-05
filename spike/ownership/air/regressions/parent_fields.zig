const Header = extern struct { value: u32 };
const Packet = extern struct {
    counter: u32,
    header: Header,
    padding: u32,
    spare: u32,
    last: Header,
};
const Other = extern struct {
    counter: u32,
    header: Header,
};

noinline fn owner(header: *Header) *Packet {
    return @fieldParentPtr("header", header);
}

noinline fn lastOwner(header: *Header) *Packet {
    return @fieldParentPtr("last", header);
}

noinline fn headerOf(packet: *Packet) *Header {
    return &packet.header;
}

export fn roundTrip() u32 {
    var packet: Packet = undefined;
    packet.counter = 0;
    owner(headerOf(&packet)).counter = 7;
    return packet.counter;
}

export fn highIndex() u32 {
    var packet: Packet = undefined;
    packet.counter = 0;
    lastOwner(&packet.last).counter = 9;
    return packet.counter;
}

noinline fn otherOwner(header: *Header) *Other {
    return @fieldParentPtr("header", header);
}

export fn otherRoundTrip() u32 {
    var other: Other = undefined;
    other.counter = 0;
    otherOwner(&other.header).counter = 11;
    return other.counter;
}

export fn differentContainer(other: *Other) *Packet {
    return owner(&other.header);
}

export fn differentField(packet: *Packet) *Packet {
    return owner(&packet.last);
}

export fn unknown(header: *Header) *Packet {
    return owner(header);
}
