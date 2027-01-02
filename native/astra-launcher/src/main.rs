#![windows_subsystem = "windows"]

use astra_launcher::acquire;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{self, Command};
use std::time::{Duration, Instant};
use std::{env, fs, io, thread};
use windows::Win32::System::Threading::CREATE_NO_WINDOW;

// 由打包器在编译时绑定，与 desktop.LAUNCHER 共用同一个会话互斥量。
const APP_ID: &str = match option_env!("ASTRA_LAUNCHER_APP_ID") {
    Some(id) => id,
    None => "Astra_Take_me_away-LauncherLab",
};

fn retry_delay(failures: &mut u32, uptime: Duration) -> Option<Duration> {
    if uptime >= Duration::from_secs(60) {
        *failures = 0;
    }
    if *failures >= 3 {
        return None;
    }
    let delay = Duration::from_secs(1 << *failures);
    *failures += 1;
    Some(delay)
}

fn supervise(hud: &Path) -> io::Result<i32> {
    let Some(_guard) = acquire(&format!("{APP_ID}-launcher"))? else {
        return Ok(0);
    };
    let mut failures = 0;
    loop {
        let start = Instant::now();
        let status = Command::new(hud)
            .arg("--background")
            .creation_flags(CREATE_NO_WINDOW.0)
            .status()?;
        let code = status.code().unwrap_or(1);
        if matches!(code, 0 | 10) {
            return Ok(0);
        }
        let Some(delay) = retry_delay(&mut failures, start.elapsed()) else {
            return Ok(code);
        };
        thread::sleep(delay);
    }
}

fn main() {
    if env::args_os().skip(1).ne(["--startup"]) {
        process::exit(2);
    }
    let Some(local) = env::var_os("LOCALAPPDATA") else {
        process::exit(1);
    };
    let root = PathBuf::from(local).join(APP_ID);
    let result = fs::create_dir_all(&root)
        .and_then(|_| env::current_exe())
        .and_then(|exe| supervise(&exe.with_file_name("AstraHUD.exe")));
    match result {
        Ok(code) => process::exit(code),
        Err(error) => {
            let _ = fs::write(root.join("startup-error.log"), error.to_string());
            process::exit(1);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_stops_on_fourth_fast_failure() {
        let mut failures = 0;
        for delay in [1, 2, 4] {
            assert_eq!(
                retry_delay(&mut failures, Duration::ZERO),
                Some(Duration::from_secs(delay))
            );
        }
        assert_eq!(
            retry_delay(&mut failures, Duration::from_millis(59_999)),
            None
        );
    }

    #[test]
    fn stable_run_resets_even_an_exhausted_budget() {
        let mut failures = 3;
        for delay in [1, 2] {
            let elapsed = if delay == 1 { 60 } else { 0 };
            assert_eq!(
                retry_delay(&mut failures, Duration::from_secs(elapsed)),
                Some(Duration::from_secs(delay))
            );
        }
    }
}
