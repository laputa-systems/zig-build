struct Counter {
    value: i32,
}

impl Counter {
    fn slot(&mut self) -> &mut i32 {
        &mut self.value
    }
}

fn main() {
    let mut counter = Counter { value: 1 };
    let first = counter.slot();
    *first += 1;
    *first += 1;
    let second = counter.slot();
    *second += 1;
    println!("{}", second);
}
