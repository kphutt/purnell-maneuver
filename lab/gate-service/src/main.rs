//! The gate service's command. See `lab/gate-service/README.md`.

fn main() {
    let args: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    if matches!(args.as_slice(), [flag] if flag == "--help" || flag == "-h") {
        println!("{}", gate_service::USAGE);
        return;
    }
    let started = gate_service::parse_args(args).and_then(|options| gate_service::start(&options));
    let (config, listener) = match started {
        Ok(started) => started,
        Err(reason) => {
            eprintln!("refused: {reason}");
            std::process::exit(2);
        }
    };
    match listener.local_addr() {
        Ok(address) => println!("listening gate {address}"),
        Err(error) => {
            eprintln!("refused: {error}");
            std::process::exit(2);
        }
    }
    if let Err(error) = gate_service::run(listener, config) {
        eprintln!("gate: {error}");
        std::process::exit(1);
    }
}
