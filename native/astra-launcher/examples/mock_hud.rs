//! 只供离线验证。模拟后台进程的回执、退出请求及指定退出码。
#![windows_subsystem = "windows"]

use astra_launcher::acquire;
use serde_json::json;
use std::process;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use std::{env, fs, io, path::PathBuf, thread};

fn run() -> io::Result<i32> {
    if env::args_os().skip(1).ne(["--background"]) {
        return Ok(98);
    }
    let widget = env::var("ASTRA_LAB_WIDGET").map_err(io::Error::other)?;
    let base = PathBuf::from(env::var_os("LOCALAPPDATA").unwrap());
    let root = base.join("Astra_Take_me_away-LauncherLab");
    let exe = env::current_exe()?;
    let pid = process::id();
    let stamp = root.join("starts");
    let previous = fs::read_to_string(&stamp)?;
    let index = previous.lines().count();
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_millis();
    fs::write(stamp, format!("{previous}{pid} {now}\n"))?;
    let Some(_guard) = acquire(&widget)? else {
        return Ok(0);
    };
    let plan = fs::read_to_string(root.join("plan"))?;
    let step = plan.split_whitespace().nth(index).unwrap_or("99");
    if step == "stable" {
        thread::sleep(Duration::from_secs(60));
        return Ok(38);
    }
    if step != "wait" {
        return Ok(step.parse().unwrap_or(99));
    }

    let requests = base.join("CodexUsagePixelMeter/requests").join(widget);
    fs::create_dir_all(&requests)?;
    let receipt = json!({"version":"lab", "pid":pid, "exe":exe});
    fs::write(root.join("instance.tmp"), receipt.to_string())?;
    fs::rename(root.join("instance.tmp"), root.join("instance.json"))?;
    let start = Instant::now();
    while start.elapsed() < Duration::from_secs(30) {
        for file in fs::read_dir(&requests)? {
            let path = file?.path();
            if path.extension().is_some_and(|s| s == "request")
                && fs::read_to_string(&path)? == "Astra_Take_me_away-LauncherLab-shutdown"
            {
                fs::rename(&path, path.with_extension(format!("{pid}.ack")))?;
                return Ok(10);
            }
        }
        thread::sleep(Duration::from_millis(50));
    }
    Ok(97)
}

fn main() {
    process::exit(run().unwrap_or(96));
}
