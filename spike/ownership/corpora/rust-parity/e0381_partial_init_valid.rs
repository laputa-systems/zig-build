struct Pair {
    left: i32,
    right: i32,
}

fn main() {
    let pair = Pair { left: 1, right: 2 };
    println!("{}", pair.left);
    println!("{}", pair.right);
}
