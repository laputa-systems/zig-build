fn formatted() -> &'static str {
    let text = format!("{}", 7);
    text.as_str()
}

fn main() {
    println!("{}", formatted());
}
