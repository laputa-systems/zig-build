fn take(_b: Box<i32>) {}

fn main() {
    let b = Box::new(5);
    take(b);
    let c = Box::new(6);
    take(c);
}
