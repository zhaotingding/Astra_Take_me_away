use regex::Regex;
use std::{
    collections::HashMap,
    fs::File,
    io::Read,
    path::Path,
    sync::LazyLock,
    time::{Duration, Instant},
};
use windows::{
    core::{BOOL, PWSTR},
    Win32::{
        Foundation::*,
        Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED},
        System::Threading::*,
        UI::WindowsAndMessaging::*,
    },
};

const MIN_HOST_WIDTH: i32 = 360;
const MIN_HOST_HEIGHT: i32 = 260;

pub fn pid(h: HWND) -> u32 {
    let mut id = 0;
    unsafe {
        GetWindowThreadProcessId(h, Some(&mut id));
    }
    id
}
pub fn title(h: HWND) -> String {
    let mut buf = [0; 512];
    let n = unsafe { GetWindowTextW(h, &mut buf) };
    String::from_utf16_lossy(&buf[..n as usize])
}
fn image(id: u32) -> Option<String> {
    let handle = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, id) }.ok()?;
    let mut buf = vec![0; 32768];
    let mut n = buf.len() as u32;
    let result = unsafe {
        let r =
            QueryFullProcessImageNameW(handle, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut n);
        let _ = CloseHandle(handle);
        r
    };
    result.ok()?;
    Some(String::from_utf16_lossy(&buf[..n as usize]))
}
fn installation(dir: &Path) -> bool {
    static ID: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r#"(?i)<Identity\b[^>]*\bName\s*=\s*"OpenAI\.Codex""#).unwrap()
    });
    if dir.join("codex-portable-launcher.txt").is_file() {
        return true;
    }
    let mut bytes = Vec::new();
    File::open(dir.join("AppxManifest.xml"))
        .and_then(|f| f.take(4096).read_to_end(&mut bytes))
        .is_ok()
        && ID.is_match(&String::from_utf8_lossy(&bytes))
}
fn matches_app(image: &str) -> bool {
    let s = image.to_ascii_lowercase();
    let path = Path::new(&s);
    if !matches!(
        path.file_name().and_then(|x| x.to_str()),
        Some("codex.exe" | "chatgpt.exe")
    ) {
        return false;
    }
    let Some(dir) = path.parent() else {
        return false;
    };
    s.contains(r"\openai.codex_")
        || s.contains(r"\openai\codex\")
        || dir.join("resources/codex.exe").is_file()
        || installation(dir)
        || (dir.ends_with("app") && dir.parent().is_some_and(installation))
}
/// 仅接受真正的顶层 Codex 主应用窗口，排除托盘右键菜单、悬浮弹窗、提示框、被拥有子窗和被 DWM 隐藏的窗口。
fn host_window_eligible(
    style: u32,
    ex_style: u32,
    has_owner: bool,
    iconic: bool,
    width: i32,
    height: i32,
    window_title: &str,
    cloaked: bool,
) -> bool {
    if has_owner || cloaked || window_title.trim().is_empty() {
        return false;
    }
    if (style & WS_CHILD.0) != 0 || (ex_style & (WS_EX_TOOLWINDOW.0 | WS_EX_NOACTIVATE.0)) != 0 {
        return false;
    }
    let resizable_or_titled_frame = (style & WS_THICKFRAME.0) != 0
        || ((style & WS_POPUP.0) == 0 && (style & WS_CAPTION.0) != 0);
    let fullscreen_app =
        !iconic && width >= 800 && height >= 600 && (ex_style & WS_EX_TOPMOST.0) == 0;
    if !resizable_or_titled_frame && !fullscreen_app {
        return false;
    }
    iconic || (width >= MIN_HOST_WIDTH && height >= MIN_HOST_HEIGHT)
}

unsafe fn is_host_window(h: HWND) -> bool {
    let has_owner = GetWindow(h, GW_OWNER).is_ok_and(|owner| !owner.0.is_null());
    let style = GetWindowLongW(h, GWL_STYLE) as u32;
    let ex_style = GetWindowLongW(h, GWL_EXSTYLE) as u32;
    let iconic = IsIconic(h).as_bool();
    let mut r = RECT::default();
    let (width, height) = if iconic {
        (0, 0)
    } else if GetWindowRect(h, &mut r).is_ok() {
        (r.right - r.left, r.bottom - r.top)
    } else {
        return false;
    };
    let mut cloaked_val: u32 = 0;
    let cloaked = DwmGetWindowAttribute(
        h,
        DWMWA_CLOAKED,
        (&mut cloaked_val as *mut u32).cast(),
        std::mem::size_of::<u32>() as u32,
    )
    .is_ok()
        && cloaked_val != 0;
    host_window_eligible(
        style,
        ex_style,
        has_owner,
        iconic,
        width,
        height,
        &title(h),
        cloaked,
    )
}

unsafe extern "system" fn candidate(h: HWND, arg: LPARAM) -> BOOL {
    let mut class = [0; 64];
    if IsWindowVisible(h).as_bool() {
        let n = GetClassNameW(h, &mut class);
        if class[..n as usize]
            .iter()
            .copied()
            .eq("Chrome_WidgetWin_1".encode_utf16())
            && is_host_window(h)
        {
            // EnumWindows calls synchronously, and the Vec lives until it returns.
            (*(arg.0 as *mut Vec<HWND>)).push(h);
        }
    }
    BOOL(1)
}
#[derive(Default)]
pub struct Desktop {
    paths: HashMap<String, (Instant, bool)>,
}
impl Desktop {
    pub fn windows(&mut self) -> windows::core::Result<Vec<(HWND, u32, String)>> {
        let mut candidates: Vec<HWND> = vec![];
        unsafe {
            EnumWindows(
                Some(candidate),
                LPARAM((&mut candidates as *mut Vec<HWND>) as isize),
            )?
        };
        // Never trust a PID across enumerations. Cache disk-based identity by path.
        let mut images = HashMap::new();
        let now = Instant::now();
        self.paths.retain(|_, (expiry, _)| *expiry > now);
        Ok(candidates
            .into_iter()
            .filter_map(|h| {
                let id = pid(h);
                let path = images.entry(id).or_insert_with(|| image(id)).as_ref()?;
                let (_, valid) = self.paths.entry(path.clone()).or_insert_with(|| {
                    let ok = matches_app(path);
                    (now + Duration::from_secs(if ok { 60 } else { 5 }), ok)
                });
                valid.then(|| (h, id, path.clone()))
            })
            .collect())
    }
}
#[test]
fn rejects_lookalikes() {
    assert!(!matches_app(r"C:\Programs\Codex\Codex.exe"));
    assert!(!matches_app(r"C:\OpenAI.Codex_fake\app\Chrome.exe"));
    assert!(matches_app(r"C:\WindowsApps\OpenAI.Codex_1\app\Codex.exe"));
    assert!(matches_app(r"C:\OpenAI\Codex\ChatGPT.exe"));
}

#[test]
fn rejects_tray_popups_menus_and_toolwindows() {
    // 真实 Codex 桌面版无边框主窗口（最大化和最小化）
    assert!(host_window_eligible(
        0x1507_0000,
        0x0024_0100,
        false,
        false,
        1920,
        1032,
        "ChatGPT",
        false
    ));
    assert!(host_window_eligible(
        0x1407_0000,
        0x0024_0100,
        false,
        true,
        160,
        28,
        "Codex",
        false
    ));
    // 全屏无边框主窗口
    assert!(host_window_eligible(
        WS_POPUP.0 | WS_VISIBLE.0,
        0x0004_0000,
        false,
        false,
        1920,
        1080,
        "Codex",
        false
    ));
    // Electron 托盘右键菜单 / 悬浮弹窗（WS_POPUP / WS_EX_TOOLWINDOW / 无标题 / 小尺寸）
    assert!(!host_window_eligible(
        WS_POPUP.0 | WS_VISIBLE.0,
        WS_EX_TOOLWINDOW.0,
        false,
        false,
        220,
        160,
        "",
        false
    ));
    assert!(!host_window_eligible(
        0x1507_0000,
        WS_EX_TOOLWINDOW.0,
        false,
        false,
        420,
        320,
        "Codex",
        false
    ));
    assert!(!host_window_eligible(
        WS_POPUP.0 | WS_VISIBLE.0,
        WS_EX_TOPMOST.0,
        false,
        false,
        260,
        200,
        "ChatGPT",
        false
    ));
    // 被主窗或托盘宿主拥有的子弹窗 / 菜单
    assert!(!host_window_eligible(
        0x1507_0000,
        0x0024_0100,
        true,
        false,
        480,
        360,
        "ChatGPT",
        false
    ));
    // 过小窗口、空标题、DWM 隐身窗口
    assert!(!host_window_eligible(
        0x1507_0000,
        0x0024_0100,
        false,
        false,
        240,
        180,
        "Codex",
        false
    ));
    assert!(!host_window_eligible(
        0x1507_0000,
        0x0024_0100,
        false,
        false,
        1920,
        1032,
        "   ",
        false
    ));
    assert!(!host_window_eligible(
        0x1507_0000,
        0x0024_0100,
        false,
        false,
        1920,
        1032,
        "ChatGPT",
        true
    ));
}
