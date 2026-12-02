fn main() {
    let borrow;
    {
        let owner = Box::new(5);
        borrow = &*owner;
        println!("{}", borrow);
    }
}
