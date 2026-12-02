fn main() {
    let mut buf = Box::new(7);
    let first = &*buf;
    buf = Box::new(8);
    println!("{}", first);
    println!("{}", buf);
}
