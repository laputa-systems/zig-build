struct Pair {
    left: i32,
    right: i32,
}

fn local() -> &'static i32 {
    let pair = Pair { left: 1, right: 2 };
    &pair.right
}

fn main() {
    println!("{}", local());
}
