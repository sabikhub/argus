//! Foreground privacy context. Sensitive values stay in the helper process.

use anyhow::{anyhow, Context};
use argus_core::privacy::PrivacyFilter;
use windows::core::{PWSTR, VARIANT};
use windows::Win32::Foundation::{CloseHandle, HANDLE, HWND, RECT};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER,
    COINIT_APARTMENTTHREADED,
};
use windows::Win32::System::StationsAndDesktops::{
    CloseDesktop, GetUserObjectInformationW, OpenInputDesktop, DESKTOP_CONTROL_FLAGS,
    DESKTOP_READOBJECTS, UOI_NAME,
};
use windows::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::UI::Accessibility::{
    CUIAutomation, IUIAutomation, IUIAutomationValuePattern, TreeScope_Descendants,
    UIA_ControlTypePropertyId, UIA_EditControlTypeId, UIA_ValuePatternId,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetForegroundWindow, GetWindowRect, GetWindowThreadProcessId,
};

use crate::pipe_protocol::CaptureConfig;

#[derive(Debug)]
pub struct ComApartment;

impl ComApartment {
    pub fn initialize() -> windows::core::Result<Self> {
        unsafe {
            CoInitializeEx(None, COINIT_APARTMENTTHREADED).ok()?;
        }
        Ok(Self)
    }
}

impl Drop for ComApartment {
    fn drop(&mut self) {
        unsafe {
            CoUninitialize();
        }
    }
}

pub struct PrivacyDecision {
    pub private: bool,
    pub blank_all: bool,
    pub window_rect: Option<RECT>,
}

impl PrivacyDecision {
    pub fn allow() -> Self {
        Self {
            private: false,
            blank_all: false,
            window_rect: None,
        }
    }

    fn blank_all() -> Self {
        Self {
            private: true,
            blank_all: true,
            window_rect: None,
        }
    }
}

struct Foreground {
    hwnd: HWND,
    app: String,
    rect: RECT,
}

pub fn decision(config: &CaptureConfig, filter: &PrivacyFilter) -> PrivacyDecision {
    if filter.is_empty() {
        return PrivacyDecision::allow();
    }
    let foreground = match foreground() {
        Ok(foreground) => foreground,
        Err(error) => {
            tracing::warn!(%error, "foreground privacy context unavailable; blanking capture");
            return PrivacyDecision::blank_all();
        }
    };
    let browser = is_browser(&foreground.app);
    let url = if browser && !config.privacy.url_patterns.is_empty() {
        match browser_url(foreground.hwnd) {
            Ok(url) if !url.trim().is_empty() => url,
            Ok(_) => {
                return PrivacyDecision {
                    private: true,
                    blank_all: false,
                    window_rect: Some(foreground.rect),
                };
            }
            Err(error) => {
                tracing::warn!(%error, "browser URL unavailable; failing privacy check closed");
                return PrivacyDecision {
                    private: true,
                    blank_all: false,
                    window_rect: Some(foreground.rect),
                };
            }
        }
    } else {
        String::new()
    };
    let private = filter.check(&foreground.app, &url).is_some();
    PrivacyDecision {
        private,
        blank_all: false,
        window_rect: valid_rect(foreground.rect).then_some(foreground.rect),
    }
}

pub fn interactive_desktop() -> bool {
    match default_desktop() {
        Ok(active) => active,
        Err(error) => {
            tracing::debug!(%error, "input desktop unavailable; suppressing capture");
            false
        }
    }
}

fn default_desktop() -> windows::core::Result<bool> {
    unsafe {
        let desktop = OpenInputDesktop(DESKTOP_CONTROL_FLAGS(0), false, DESKTOP_READOBJECTS)?;
        let result = (|| {
            let mut buffer = [0u16; 260];
            let mut needed = 0u32;
            GetUserObjectInformationW(
                HANDLE(desktop.0),
                UOI_NAME,
                Some(buffer.as_mut_ptr().cast()),
                std::mem::size_of_val(&buffer) as u32,
                Some(&mut needed),
            )?;
            let length = buffer
                .iter()
                .position(|value| *value == 0)
                .unwrap_or(buffer.len());
            let name = String::from_utf16_lossy(&buffer[..length]);
            tracing::debug!(desktop = %name, "input desktop detected");
            Ok(name.eq_ignore_ascii_case("default"))
        })();
        let _ = CloseDesktop(desktop);
        result
    }
}

fn foreground() -> anyhow::Result<Foreground> {
    unsafe {
        let hwnd = GetForegroundWindow();
        if hwnd.0.is_null() {
            return Err(anyhow!("there is no foreground window"));
        }
        let mut rect = RECT::default();
        GetWindowRect(hwnd, &mut rect).context("GetWindowRect failed")?;
        if !valid_rect(rect) {
            return Err(anyhow!("foreground window rectangle is empty"));
        }
        let mut process_id = 0u32;
        if GetWindowThreadProcessId(hwnd, Some(&mut process_id)) == 0 || process_id == 0 {
            return Err(anyhow!("foreground process ID is unavailable"));
        }
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, process_id)?;
        let process = OwnedHandle(process);
        let mut path = vec![0u16; 32_768];
        let mut length = path.len() as u32;
        QueryFullProcessImageNameW(
            process.0,
            PROCESS_NAME_WIN32,
            PWSTR(path.as_mut_ptr()),
            &mut length,
        )?;
        path.truncate(length as usize);
        let path = String::from_utf16(&path)?;
        let app = std::path::Path::new(&path)
            .file_name()
            .and_then(|name| name.to_str())
            .filter(|name| !name.is_empty())
            .context("foreground process has no executable name")?
            .to_owned();
        Ok(Foreground { hwnd, app, rect })
    }
}

fn valid_rect(rect: RECT) -> bool {
    rect.right > rect.left && rect.bottom > rect.top
}

fn is_browser(app: &str) -> bool {
    matches!(
        app.to_ascii_lowercase().as_str(),
        "chrome.exe" | "msedge.exe" | "firefox.exe"
    )
}

fn browser_url(hwnd: HWND) -> anyhow::Result<String> {
    unsafe {
        let automation: IUIAutomation =
            CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)?;
        let root = automation.ElementFromHandle(hwnd)?;
        let condition = automation.CreatePropertyCondition(
            UIA_ControlTypePropertyId,
            &VARIANT::from(UIA_EditControlTypeId.0),
        )?;
        let elements = root.FindAll(TreeScope_Descendants, &condition)?;
        let length = elements.Length()?.min(128);
        for index in 0..length {
            let element = elements.GetElement(index)?;
            let automation_id = element
                .CurrentAutomationId()
                .ok()
                .and_then(|value| String::try_from(value).ok())
                .unwrap_or_default()
                .to_ascii_lowercase();
            let name = element
                .CurrentName()
                .ok()
                .and_then(|value| String::try_from(value).ok())
                .unwrap_or_default()
                .to_ascii_lowercase();
            let address_field = automation_id.contains("urlbar")
                || automation_id.contains("address")
                || name.contains("address")
                || name.contains("search");
            if !address_field {
                continue;
            }
            let Ok(pattern) =
                element.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            else {
                continue;
            };
            let value = pattern.CurrentValue()?;
            let value = String::try_from(value)?;
            if !value.trim().is_empty() {
                return Ok(value);
            }
        }
    }
    Err(anyhow!("no browser address-bar value was found"))
}

struct OwnedHandle(HANDLE);

impl Drop for OwnedHandle {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}
