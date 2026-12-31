//! Reading the vector files with `tinyjson`, shared by the two ML-DSA test binaries.

use std::collections::HashMap;
use tinyjson::JsonValue;

pub type Object = HashMap<String, JsonValue>;

pub fn parse(json: &str) -> JsonValue {
    json.parse().expect("the vector file is not JSON")
}

pub fn obj(value: &JsonValue) -> &Object {
    value.get().expect("not an object")
}

pub fn list<'a>(object: &'a Object, key: &str) -> &'a [JsonValue] {
    object[key].get::<Vec<JsonValue>>().expect("not a list")
}

pub fn text<'a>(object: &'a Object, key: &str) -> &'a str {
    object[key].get::<String>().expect("not text")
}

pub fn number(object: &Object, key: &str) -> usize {
    let number = *object[key].get::<f64>().expect("not a number");
    number as usize
}

pub fn unhex(hex: &str) -> Vec<u8> {
    assert!(hex.len().is_multiple_of(2), "odd number of hex digits");
    (0..hex.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).expect("not hex"))
        .collect()
}

/// The bytes as one of the library's fixed-size arrays.
pub fn array<T: for<'a> TryFrom<&'a [u8]>>(bytes: &[u8]) -> T {
    T::try_from(bytes).unwrap_or_else(|_| panic!("{} bytes is the wrong length", bytes.len()))
}
