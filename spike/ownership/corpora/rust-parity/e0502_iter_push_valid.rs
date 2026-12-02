fn main() {
    let mut v = vec![0, 1, 2, 3];
    let n = v.len();
    for i in 0..n {
        let item = v[i];
        v.push(item);
    }
    println!("{}", v.len());
}
