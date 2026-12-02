fn main() {
    let mut value = 1;
    let shared = &value;
    let mutable = &mut value;
    *mutable += 1;
    println!("{}", shared);
}
