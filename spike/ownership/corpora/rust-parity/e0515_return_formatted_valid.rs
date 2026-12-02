use std::fmt::Write;

fn formatted(buf: &mut String) -> &str {
    write!(buf, "{}", 7).unwrap();
    buf.as_str()
}

fn main() {
    let mut buf = String::new();
    println!("{}", formatted(&mut buf));
}
