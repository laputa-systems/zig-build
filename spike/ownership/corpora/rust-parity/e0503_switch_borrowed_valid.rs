fn main() {
    let mut state = 0;
    let borrow = &mut state;
    match *borrow {
        0 => *borrow = 1,
        _ => *borrow = 2,
    }
    println!("{}", borrow);
}
