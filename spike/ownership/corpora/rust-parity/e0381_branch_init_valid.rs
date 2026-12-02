fn enabled() -> bool {
    std::env::args().count() > 100
}

fn main() {
    let x: i32;
    if enabled() {
        x = 7;
    } else {
        x = 8;
    }
    println!("{}", x);
}
