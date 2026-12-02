fn fill(buf: &mut [i32; 4]) -> &[i32] {
    *buf = [1, 2, 3, 4];
    &buf[..]
}

fn main() {
    let mut storage = [0; 4];
    println!("{}", fill(&mut storage)[0]);
}
