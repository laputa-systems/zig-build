fn make() -> i32 {
    7
}

fn main() {
    let value = make();
    let first: &i32 = &value;
    println!("{}", first);
}
