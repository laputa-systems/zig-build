const std = @import("std");

pub fn build(b: *std.Build) void {
    const target = b.standardTargetOptions(.{});
    const optimize = b.standardOptimizeOption(.{});

    const checker = b.addModule("ownership_checker", .{
        .root_source_file = b.path("root.zig"),
        .target = target,
        .optimize = optimize,
    });

    const exe = b.addExecutable(.{
        .name = "ownership-checker",
        .root_module = b.createModule(.{
            .root_source_file = b.path("main.zig"),
            .target = target,
            .optimize = optimize,
            .imports = &.{.{ .name = "ownership_checker", .module = checker }},
        }),
        .use_llvm = true,
    });
    b.installArtifact(exe);

    const tests = b.addTest(.{ .root_module = checker, .use_llvm = true });
    const run_tests = b.addRunArtifact(tests);
    const test_step = b.step("test", "Run the checker library tests");
    test_step.dependOn(&run_tests.step);

    const contract_data = b.addOptions();
    contract_data.addOptionPathDirectory("directory", b.path("../contracts"));
    const contract_data_tests = b.addTest(.{
        .root_module = b.createModule(.{
            .root_source_file = b.path("contract_data_test.zig"),
            .target = target,
            .optimize = optimize,
            .imports = &.{
                .{ .name = "ownership_checker", .module = checker },
                .{ .name = "contract_data_options", .module = contract_data.createModule() },
            },
        }),
        .use_llvm = true,
    });
    const run_contract_data_tests = b.addRunArtifact(contract_data_tests);
    run_contract_data_tests.has_side_effects = true;
    test_step.dependOn(&run_contract_data_tests.step);
}
