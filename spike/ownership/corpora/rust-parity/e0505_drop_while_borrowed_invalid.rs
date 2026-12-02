fn main() {
    let b = Box::new(7);
    let borrow = &*b;
    drop(b);
    println!("{}", borrow);
}
