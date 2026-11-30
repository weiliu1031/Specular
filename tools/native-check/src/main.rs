use std::path::PathBuf;
use std::process::ExitCode;

use tlx_sema::Program;

fn main() -> ExitCode {
    let mut args = std::env::args().skip(1);
    let mut includes: Vec<PathBuf> = Vec::new();
    let mut spec: Option<PathBuf> = None;

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "-h" | "--help" => {
                println!("usage: specular-sema [-I DIR]... <Spec.tla>");
                return ExitCode::SUCCESS;
            }
            "-I" => {
                let Some(dir) = args.next() else {
                    eprintln!("specular-sema: -I requires a directory argument");
                    return ExitCode::from(2);
                };
                includes.push(PathBuf::from(dir));
            }
            _ if spec.is_none() => {
                spec = Some(PathBuf::from(arg));
            }
            _ => {
                eprintln!("specular-sema: unexpected argument: {arg}");
                return ExitCode::from(2);
            }
        }
    }

    let Some(spec) = spec else {
        eprintln!("usage: specular-sema [-I DIR]... <Spec.tla>");
        return ExitCode::from(2);
    };

    match Program::load_with_late(&spec, &includes, &[]) {
        Ok(_) => ExitCode::SUCCESS,
        Err(errors) => {
            for err in errors {
                eprintln!("{err}");
            }
            ExitCode::from(2)
        }
    }
}
