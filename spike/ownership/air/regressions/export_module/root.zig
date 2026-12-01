const dep = @import("dep");
export fn caller(p: *u8) *u8 {
    return dep.identity(p);
}
