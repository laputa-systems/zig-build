fn main() {
    let b = Box::new(7);
    let borrow = &*b;
    println!("{}", borrow);
    drop(b);
}
