fn main() {
    let mut v = vec![0, 1, 2, 3];
    for item in &v {
        v.push(*item);
    }
    println!("{}", v.len());
}
