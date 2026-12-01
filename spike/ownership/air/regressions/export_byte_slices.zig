noinline fn consume(bytes: []const u8) usize {
    return bytes.len;
}

noinline fn consumeMutable(bytes: []u8) usize {
    return bytes.len;
}

noinline fn consumeWords(words: []u32) usize {
    return words.len;
}

export fn literal() usize {
    return consume("retained");
}

export fn emptyLiteral() usize {
    return consume("");
}

export fn projectedLiteral() usize {
    return consume("retained"[1..]);
}

export fn mutableLiteral() usize {
    return consumeMutable(@constCast("retained"));
}

export fn emptyMutable() usize {
    return consumeMutable(&.{});
}

export fn emptyMutableWords() usize {
    return consumeWords(&.{});
}

export fn projectedMutable() usize {
    return consumeMutable(@constCast("retained"[1..]));
}
