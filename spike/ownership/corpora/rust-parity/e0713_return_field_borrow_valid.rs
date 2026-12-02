struct Holder<'a> {
    data: &'a mut String,
}

impl<'a> Drop for Holder<'a> {
    fn drop(&mut self) {
        self.data.push_str("being dropped");
    }
}

fn demo(holder: Holder<'_>) -> String {
    holder.data.clone()
}

fn main() {
    let mut text = String::from("text");
    println!("{}", demo(Holder { data: &mut text }));
}
