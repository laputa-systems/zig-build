struct Holder<'a> {
    p: &'a i32,
}

fn local<'a>() -> Holder<'a> {
    let x = 7;
    Holder { p: &x }
}

fn main() {
    println!("{}", local().p);
}
