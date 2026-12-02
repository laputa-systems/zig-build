fn main() {
    let mut list = vec![1, 2];
    let first = &mut list[0];
    *first += 1;
    *first += 1;
    let second = &mut list[0];
    *second += 1;
    println!("{}", second);
}
