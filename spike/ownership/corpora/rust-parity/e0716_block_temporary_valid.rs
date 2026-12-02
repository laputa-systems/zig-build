struct Text {
    buf: Vec<i32>,
}

impl Text {
    fn make() -> Text {
        Text { buf: vec![7; 4] }
    }

    fn first(&self) -> &i32 {
        &self.buf[0]
    }
}

fn main() {
    let first = *Text::make().first();
    println!("{}", first);
}
