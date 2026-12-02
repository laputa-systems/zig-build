fn take(_b: Box<i32>) {}

fn main() {
    let b = Box::new(7);
    let borrow = &*b;
    println!("{}", borrow);
    take(b);
}
