struct List<T> {
    value: T,
    next: Option<Box<List<T>>>,
}

fn to_refs<T>(mut list: &mut List<T>) -> Vec<&mut T> {
    let mut result = vec![];
    loop {
        result.push(&mut list.value);
        if let Some(next) = list.next.as_mut() {
            list = next;
        } else {
            return result;
        }
    }
}

fn main() {
    let mut head = List {
        value: 1,
        next: Some(Box::new(List {
            value: 2,
            next: Some(Box::new(List { value: 3, next: None })),
        })),
    };
    let refs = to_refs(&mut head);
    drop(head);
    for p in refs {
        *p += 10;
        println!("{}", p);
    }
}
