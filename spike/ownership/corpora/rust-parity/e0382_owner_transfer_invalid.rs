struct Owner {
    ptr: Box<i32>,
}

fn release(_owner: Owner) {}

fn main() {
    let owner = Owner { ptr: Box::new(5) };
    release(owner);
    println!("{}", owner.ptr);
}
