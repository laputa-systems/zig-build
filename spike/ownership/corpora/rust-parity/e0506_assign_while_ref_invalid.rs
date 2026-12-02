fn main() {
    let mut value = 5;
    let borrow = &value;
    value = 6;
    println!("{}", borrow);
}
