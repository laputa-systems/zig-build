const std = @import("std");
const project = @import("build.zig");

pub fn build(b: *std.Build) !void {
    const configured = project.build(b);
    if (@TypeOf(configured) != void) try configured;
    const tests = b.top_level_steps.get("test") orelse return error.NoPackageTestStep;
    const compilation = b.step("ownership-test-builds", "Compile the configured package tests");
    const arena = b.graph.arena;
    var pending: std.ArrayList(*std.Build.Step) = .empty;
    try pending.append(arena, &tests.step);
    var visited: std.AutoHashMapUnmanaged(*std.Build.Step, void) = .empty;
    while (pending.pop()) |step| {
        if ((try visited.getOrPut(arena, step)).found_existing) continue;
        try pending.appendSlice(arena, step.dependencies.items);
        const compile = step.cast(std.Build.Step.Compile) orelse continue;
        if (compile.kind != .@"test") continue;
        compile.generated_bin = .none;
        compile.use_llvm = false;
        compile.incremental = false;
        compile.root_module.strip = true;
        compilation.dependOn(step);
    }
    if (compilation.dependencies.items.len == 0) return error.NoPackageTestBuilds;
    std.debug.print("ownership-test-count {d}\n", .{compilation.dependencies.items.len});
}
