// Runs a wasm32-wasip1 test binary with Node's WASI, so the stack the signature needs can be
// measured in wasm. The command is beside the `stack` test in crates/token/src/signature.rs.
import { WASI } from 'node:wasi';
import { readFileSync } from 'node:fs';
const [file, ...args] = process.argv.slice(2);
const wasi = new WASI({ version: 'preview1', args: [file, ...args], env: process.env });
const module = await WebAssembly.compile(readFileSync(file));
const instance = await WebAssembly.instantiate(module, wasi.getImportObject());
process.exitCode = wasi.start(instance);
