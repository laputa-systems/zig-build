fn main() {
    let mut value = 5;
    let borrow = &value;
    println!("{}", borrow);
    value = 6;
    let again = &value;
    println!("{}", again);
}
