fn main() {
    let mut buf = Box::new(7);
    let first = &*buf;
    println!("{}", first);
    buf = Box::new(8);
    println!("{}", buf);
}
