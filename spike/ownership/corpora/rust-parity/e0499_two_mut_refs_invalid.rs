fn main() {
    let mut value = 1;
    let first = &mut value;
    let second = &mut value;
    *first += 1;
    *second += 1;
    *first += 1;
    println!("{}", first);
}
