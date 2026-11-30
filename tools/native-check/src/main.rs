mod vav;

use std::path::PathBuf;
use std::process::ExitCode;

use serde_json::json;
use tlx_sema::Program;

fn main() -> ExitCode {
    let mut args = std::env::args().skip(1);
    let mut includes: Vec<PathBuf> = Vec::new();
    let mut spec: Option<PathBuf> = None;
    let mut vav_mode = false;
    let mut json_mode = false;

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "-h" | "--help" => {
                println!("usage: specular-sema [--vav] [--json] [-I DIR]... <Spec.tla>");
                return ExitCode::SUCCESS;
            }
            "--vav" => vav_mode = true,
            "--json" => json_mode = true,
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
        eprintln!("usage: specular-sema [--vav] [--json] [-I DIR]... <Spec.tla>");
        return ExitCode::from(2);
    };

    match Program::load_with_late(&spec, &includes, &[]) {
        Ok(mut prog) => {
            if vav_mode {
                let (issues, raw_output) = vav::run_vav(&mut prog);
                if json_mode {
                    println!(
                        "{}",
                        json!({
                            "issues": issues,
                            "raw_output": raw_output,
                        })
                    );
                } else {
                    println!("{raw_output}");
                }
            }
            ExitCode::SUCCESS
        }
        Err(errors) => {
            for err in errors {
                eprintln!("{err}");
            }
            ExitCode::from(2)
        }
    }
}
