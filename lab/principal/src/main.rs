//! The principal's command. See `lab/principal/README.md`.
//!
//! This file only gathers what the library must not read itself: the arguments, the
//! clock and the random bytes. They come from `/dev/urandom`. On Windows that file does not
//! exist, so the command refuses there unless `--random-from-stdin` says to read them from
//! standard input. It never picks standard input by itself.

use std::time::{SystemTime, UNIX_EPOCH};

use principal::{parse_args, public_key_text, random_from, start_run, Error, USAGE};

const RANDOM_SOURCE: &str = "/dev/urandom";

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if matches!(args.as_slice(), [flag] if flag == "--help" || flag == "-h") {
        println!("{USAGE}");
        return;
    }
    let result = parse_args(&args).and_then(|inputs| {
        let now = now()?;
        if inputs.random_from_stdin {
            let random = random_from(&mut std::io::stdin().lock())?;
            return start_run(&inputs, &mut random.as_slice(), now);
        }
        let mut random = std::fs::File::open(RANDOM_SOURCE)
            .map_err(|e| Error::Refused(format!("{RANDOM_SOURCE}: {e}")))?;
        start_run(&inputs, &mut random, now)
    });
    match result {
        Ok(started) => {
            println!("{}", started.run_id);
            println!("{}", public_key_text(&started.public_key));
        }
        Err(error) => {
            eprintln!("principal: {error}");
            if matches!(error, Error::Usage(_)) {
                eprintln!("\n{USAGE}");
                std::process::exit(2);
            }
            std::process::exit(1);
        }
    }
}

fn now() -> Result<u64, Error> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|since| since.as_secs())
        .map_err(|_| Error::Refused("the clock is before 1970".to_string()))
}
