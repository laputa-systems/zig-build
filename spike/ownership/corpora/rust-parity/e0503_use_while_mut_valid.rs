fn main() {
    let mut value = 3;
    let sum = value + 1;
    let borrow = &mut value;
    *borrow = sum;
    println!("{}", borrow);
}
