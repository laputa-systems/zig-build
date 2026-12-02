struct Holder<'a> {
    p: &'a i32,
}

fn wrap(x: &i32) -> Holder<'_> {
    Holder { p: x }
}

fn main() {
    let x = 7;
    println!("{}", wrap(&x).p);
}
