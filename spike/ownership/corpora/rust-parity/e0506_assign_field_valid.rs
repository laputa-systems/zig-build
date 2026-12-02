struct Pair {
    left: i32,
    right: i32,
}

fn main() {
    let mut pair = Pair { left: 1, right: 2 };
    let borrow = &pair.left;
    println!("{}", borrow);
    pair.left = 9;
    println!("{}", pair.left);
    println!("{}", pair.right);
}
