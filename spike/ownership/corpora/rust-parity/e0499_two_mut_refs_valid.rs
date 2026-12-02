fn main() {
    let mut value = 1;
    let first = &mut value;
    *first += 1;
    *first += 1;
    let second = &mut value;
    *second += 1;
    println!("{}", second);
}
