fn main() {
    let borrow;
    {
        let inner = 5;
        borrow = &inner;
        println!("{}", borrow);
    }
}
