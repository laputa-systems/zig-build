fn take(_b: Box<i32>) {}

fn main() {
    let b = Box::new(5);
    for _ in 0..2 {
        take(b);
    }
}
