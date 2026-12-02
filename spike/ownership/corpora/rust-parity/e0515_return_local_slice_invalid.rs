fn local<'a>() -> &'a [i32] {
    let buf = [1, 2, 3, 4];
    &buf[..]
}

fn main() {
    println!("{}", local()[0]);
}
