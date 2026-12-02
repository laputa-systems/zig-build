fn make() -> i32 {
    7
}

fn main() {
    let first: &i32;
    first = &make();
    println!("{}", first);
}
