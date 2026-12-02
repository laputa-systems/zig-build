struct Holder<'a> {
    data: &'a mut String,
}

impl<'a> Drop for Holder<'a> {
    fn drop(&mut self) {
        self.data.push_str("being dropped");
    }
}

fn demo<'a>(holder: Holder<'a>) -> &'a mut String {
    let p = &mut *holder.data;
    p
}

fn main() {
    let mut text = String::from("text");
    println!("{}", demo(Holder { data: &mut text }));
}
