fn take(_b: Box<i32>) {}

fn main() {
    let b = Box::new(5);
    take(b);
    println!("{}", b);
}
