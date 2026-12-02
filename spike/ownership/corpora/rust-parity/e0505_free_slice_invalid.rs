fn main() {
    let items = vec![7, 7, 7, 7];
    let first = &items[0];
    drop(items);
    println!("{}", first);
}
