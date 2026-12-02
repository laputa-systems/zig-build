struct Owner<'a> {
    r: &'a mut i32,
}

impl<'a> Drop for Owner<'a> {
    fn drop(&mut self) {
        *self.r += 1;
    }
}

fn peek<'a, 'b>(owner: &'b mut Owner<'a>) -> &'b mut i32 {
    &mut *owner.r
}

fn main() {
    let mut value = 7;
    let mut owner = Owner { r: &mut value };
    println!("{}", peek(&mut owner));
}
