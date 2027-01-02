use std::io;
use std::os::windows::io::{FromRawHandle, OwnedHandle};
use windows::core::HSTRING;
use windows::Win32::Foundation::{GetLastError, SetLastError, ERROR_ALREADY_EXISTS, ERROR_SUCCESS};
use windows::Win32::System::Threading::CreateMutexW;

// 与 hud/native_window.py 对齐。只持有句柄，不继承给子进程，也不请求所有权。
pub fn acquire(name: &str) -> io::Result<Option<OwnedHandle>> {
    let name = HSTRING::from(format!("Local\\{name}"));
    // SAFETY: name 在调用期间有效，成功返回的独立句柄只交给 OwnedHandle 一次。
    unsafe {
        SetLastError(ERROR_SUCCESS);
        let handle = CreateMutexW(None, false, &name).map_err(io::Error::other)?;
        let exists = GetLastError() == ERROR_ALREADY_EXISTS;
        let owned = OwnedHandle::from_raw_handle(handle.0);
        Ok((!exists).then_some(owned))
    }
}
