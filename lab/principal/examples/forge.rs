//! A test helper that plays an agent forging a list. It reads seeds from standard input, one
//! a line in hex, signs a token for one `GET` with each, under the principal's key id, and
//! prints one token a line. No seed at all is an error. The end-to-end test
//! (`lab/gate-service/test_end_to_end.py`) sends these tokens to the real gate, which must
//! refuse them.
//!
//!     cargo run -p principal --example forge -- RUN_ID EXPIRES AUTHORITY PATH < SEEDS

use gate::{observe, RequestFacts};
use seal::{learn, seal_signed, KeyId, RunId, SigningKey};

fn forge(args: &[String], seeds: &str) -> Result<Vec<String>, String> {
    let [run_id, expires, authority, path] = args else {
        return Err("needs RUN_ID EXPIRES AUTHORITY PATH".to_string());
    };
    if seeds.lines().next().is_none() {
        return Err("no seed on standard input".to_string());
    }
    seeds
        .lines()
        .map(|seed| forge_one(seed, run_id, expires, authority, path))
        .collect()
}

fn forge_one(
    seed: &str,
    run_id: &str,
    expires: &str,
    authority: &str,
    path: &str,
) -> Result<String, String> {
    let seed: Vec<u8> = seed
        .as_bytes()
        .chunks(2)
        .map(|pair| {
            std::str::from_utf8(pair)
                .ok()
                .and_then(|p| u8::from_str_radix(p, 16).ok())
        })
        .collect::<Option<_>>()
        .ok_or("the seed is not hex")?;
    let id = KeyId::new(principal::KEY_ID.as_bytes()).map_err(|e| format!("{e:?}"))?;
    let key = SigningKey::from_seed(id, &seed).map_err(|e| format!("{e:?}"))?;
    let target = observe(&RequestFacts {
        method: b"GET",
        scheme: b"http",
        authority: authority.as_bytes(),
        path: path.as_bytes(),
        mcp: None,
    })
    .map_err(|e| format!("{e:?}"))?;
    let run = RunId::new(run_id.as_bytes()).map_err(|e| format!("{e:?}"))?;
    let expires = expires.parse().map_err(|e| format!("{e}"))?;
    seal_signed(&key, expires, run, &learn(&[target])).map_err(|e| format!("{e:?}"))
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let forged = std::io::read_to_string(std::io::stdin())
        .map_err(|e| format!("standard input: {e}"))
        .and_then(|seeds| forge(&args, &seeds));
    match forged {
        Ok(tokens) => println!("{}", tokens.join("\n")),
        Err(error) => {
            eprintln!("forge: {error}");
            std::process::exit(1);
        }
    }
}
