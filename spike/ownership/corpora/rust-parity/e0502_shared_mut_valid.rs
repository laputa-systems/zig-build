fn main() {
    let mut value = 1;
    let shared = &value;
    println!("{}", shared);
    let mutable = &mut value;
    *mutable += 1;
    println!("{}", mutable);
}
