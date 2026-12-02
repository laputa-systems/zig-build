use std::collections::HashMap;

fn process_or_default(map: &mut HashMap<u8, u8>, key: u8) {
    match map.get_mut(&key) {
        Some(value) => {
            for i in 0..64 {
                map.insert(128 + i, 0);
            }
            *value += 1;
        }
        None => {
            map.insert(key, 0);
        }
    }
}

fn main() {
    let mut map = HashMap::new();
    process_or_default(&mut map, 1);
    process_or_default(&mut map, 1);
    println!("{}", map.len());
}
