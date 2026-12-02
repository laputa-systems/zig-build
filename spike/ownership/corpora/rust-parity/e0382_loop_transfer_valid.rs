fn take(_b: Box<i32>) {}

fn main() {
    for _ in 0..2 {
        let b = Box::new(5);
        take(b);
    }
}
