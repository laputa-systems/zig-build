use std::collections::HashMap;

fn get_default(map: &mut HashMap<u8, u8>, key: u8) -> &mut u8 {
    match map.get_mut(&key) {
        Some(value) => value,
        None => {
            map.insert(key, 0);
            map.get_mut(&key).unwrap()
        }
    }
}

fn main() {
    let mut map = HashMap::new();
    *get_default(&mut map, 1) += 5;
    println!("{}", get_default(&mut map, 1));
}
