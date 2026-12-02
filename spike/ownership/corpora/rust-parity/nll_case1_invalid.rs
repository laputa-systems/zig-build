fn capitalize(slice: &mut [char]) {
    for c in slice.iter_mut() {
        *c = c.to_ascii_uppercase();
    }
}

fn main() {
    let mut data = vec!['a', 'b', 'c'];
    let slice = &mut data[..];
    data.push('d');
    data.push('e');
    data.push('f');
    capitalize(slice);
    println!("{}", data.len());
}
