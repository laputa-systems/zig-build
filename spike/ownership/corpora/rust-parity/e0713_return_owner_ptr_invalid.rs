struct Owner<'a> {
    r: &'a mut i32,
}

impl<'a> Drop for Owner<'a> {
    fn drop(&mut self) {
        *self.r += 1;
    }
}

fn peek<'a>(owner: Owner<'a>) -> &'a mut i32 {
    &mut *owner.r
}

fn main() {
    let mut value = 7;
    println!("{}", peek(Owner { r: &mut value }));
}
