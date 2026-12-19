//! Per-output DXGI capture with a same-monitor GDI fallback.

use std::collections::{HashMap, HashSet};

use anyhow::{anyhow, Context};
use windows::core::{Interface, PCWSTR};
use windows::Win32::Foundation::{HANDLE, HMODULE, LPARAM, RECT};
use windows::Win32::Graphics::Direct3D::D3D_DRIVER_TYPE_UNKNOWN;
use windows::Win32::Graphics::Direct3D11::{
    D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext, ID3D11Texture2D, D3D11_CPU_ACCESS_READ,
    D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAPPED_SUBRESOURCE, D3D11_MAP_READ, D3D11_SDK_VERSION,
    D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING,
};
use windows::Win32::Graphics::Dxgi::Common::{
    DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_MODE_ROTATION_IDENTITY, DXGI_MODE_ROTATION_UNSPECIFIED,
    DXGI_SAMPLE_DESC,
};
use windows::Win32::Graphics::Dxgi::{
    CreateDXGIFactory1, IDXGIAdapter1, IDXGIFactory1, IDXGIOutput1, IDXGIOutputDuplication,
    IDXGIResource, DXGI_OUTDUPL_FRAME_INFO,
};
use windows::Win32::Graphics::Gdi::{
    BitBlt, CreateCompatibleDC, CreateDCW, CreateDIBSection, DeleteDC, DeleteObject,
    EnumDisplayMonitors, GdiFlush, GetMonitorInfoW, SelectObject, BITMAPINFO, BITMAPINFOHEADER,
    BI_RGB, CAPTUREBLT, DIB_RGB_COLORS, HBITMAP, HDC, HMONITOR, MONITORINFOEXW, SRCCOPY,
};

use crate::pipe_protocol::CaptureBackend;

#[derive(Clone, Debug)]
pub struct Monitor {
    pub device: String,
    pub rect: RECT,
    pub index: u8,
}

pub struct RawFrame {
    pub width: u32,
    pub height: u32,
    pub bgra: Vec<u8>,
    pub monitor: Monitor,
}

pub struct CaptureOutcome {
    pub frame: RawFrame,
    pub backend: CaptureBackend,
    pub dxgi_fell_back: bool,
}

pub struct CaptureBatch {
    pub captures: Vec<CaptureOutcome>,
    pub failures: u64,
}

#[derive(Default)]
pub struct CaptureEngine {
    outputs: HashMap<String, DxgiOutput>,
}

struct DxgiOutput {
    device: ID3D11Device,
    context: ID3D11DeviceContext,
    duplication: IDXGIOutputDuplication,
    staging: Option<ID3D11Texture2D>,
    width: u32,
    height: u32,
}

impl CaptureEngine {
    pub fn capture_all(&mut self) -> anyhow::Result<CaptureBatch> {
        let monitors = enumerate_monitors()?;
        let connected: HashSet<String> = monitors
            .iter()
            .map(|monitor| monitor.device.clone())
            .collect();
        self.outputs.retain(|device, _| connected.contains(device));
        let mut captures = Vec::with_capacity(monitors.len());
        let mut failures = 0u64;
        for monitor in monitors {
            match self.capture_one(monitor) {
                Ok(capture) => captures.push(capture),
                Err(error) => {
                    failures = failures.saturating_add(1);
                    tracing::warn!(%error, "both screenshot backends failed for one monitor");
                }
            }
        }
        Ok(CaptureBatch { captures, failures })
    }

    fn capture_one(&mut self, monitor: Monitor) -> anyhow::Result<CaptureOutcome> {
        #[cfg(debug_assertions)]
        if std::env::var_os("ARGUS_FORCE_GDI").is_some() {
            return Ok(CaptureOutcome {
                frame: capture_gdi(monitor)?,
                backend: CaptureBackend::Gdi,
                dxgi_fell_back: true,
            });
        }
        if !self.outputs.contains_key(&monitor.device) {
            match create_dxgi_output(&monitor) {
                Ok(output) => {
                    self.outputs.insert(monitor.device.clone(), output);
                }
                Err(error) => {
                    tracing::debug!(%error, "DXGI output unavailable; using GDI");
                }
            }
        }
        if let Some(output) = self.outputs.get_mut(&monitor.device) {
            match read_dxgi(output, &monitor) {
                Ok(frame) => {
                    return Ok(CaptureOutcome {
                        frame,
                        backend: CaptureBackend::Dxgi,
                        dxgi_fell_back: false,
                    });
                }
                Err(error) => {
                    tracing::debug!(%error, "DXGI frame failed; recreating output and using GDI");
                }
            }
            self.outputs.remove(&monitor.device);
        }
        Ok(CaptureOutcome {
            frame: capture_gdi(monitor)?,
            backend: CaptureBackend::Gdi,
            dxgi_fell_back: true,
        })
    }
}

fn enumerate_monitors() -> anyhow::Result<Vec<Monitor>> {
    let mut handles = Vec::new();
    unsafe {
        let result = EnumDisplayMonitors(
            HDC::default(),
            None,
            Some(monitor_callback),
            LPARAM(&mut handles as *mut Vec<HMONITOR> as isize),
        );
        if !result.as_bool() {
            return Err(windows::core::Error::from_win32().into());
        }
    }
    let mut monitors = Vec::new();
    for handle in handles {
        let mut info = MONITORINFOEXW {
            monitorInfo: windows::Win32::Graphics::Gdi::MONITORINFO {
                cbSize: std::mem::size_of::<MONITORINFOEXW>() as u32,
                ..Default::default()
            },
            ..Default::default()
        };
        if !unsafe { GetMonitorInfoW(handle, &mut info.monitorInfo) }.as_bool() {
            continue;
        }
        let length = info
            .szDevice
            .iter()
            .position(|value| *value == 0)
            .unwrap_or(info.szDevice.len());
        let device = String::from_utf16(&info.szDevice[..length])?;
        if info.monitorInfo.rcMonitor.right <= info.monitorInfo.rcMonitor.left
            || info.monitorInfo.rcMonitor.bottom <= info.monitorInfo.rcMonitor.top
        {
            continue;
        }
        monitors.push((device, info.monitorInfo.rcMonitor));
    }
    monitors.sort_by(|left, right| {
        (left.1.left, left.1.top, &left.0).cmp(&(right.1.left, right.1.top, &right.0))
    });
    if monitors.len() > 16 {
        tracing::warn!(
            monitors = monitors.len(),
            "only the first 16 monitors fit the server contract"
        );
        monitors.truncate(16);
    }
    if monitors.is_empty() {
        return Err(anyhow!("no capture-capable monitors were found"));
    }
    Ok(monitors
        .into_iter()
        .enumerate()
        .map(|(index, (device, rect))| Monitor {
            device,
            rect,
            index: index as u8,
        })
        .collect())
}

unsafe extern "system" fn monitor_callback(
    monitor: HMONITOR,
    _dc: HDC,
    _rect: *mut RECT,
    data: LPARAM,
) -> windows::Win32::Foundation::BOOL {
    if data.0 != 0 {
        (*(data.0 as *mut Vec<HMONITOR>)).push(monitor);
    }
    true.into()
}

fn create_dxgi_output(monitor: &Monitor) -> anyhow::Result<DxgiOutput> {
    unsafe {
        let factory: IDXGIFactory1 = CreateDXGIFactory1()?;
        for adapter_index in 0.. {
            let Ok(adapter) = factory.EnumAdapters1(adapter_index) else {
                break;
            };
            for output_index in 0.. {
                let Ok(output) = adapter.EnumOutputs(output_index) else {
                    break;
                };
                let description = output.GetDesc()?;
                let length = description
                    .DeviceName
                    .iter()
                    .position(|value| *value == 0)
                    .unwrap_or(description.DeviceName.len());
                if String::from_utf16_lossy(&description.DeviceName[..length]) != monitor.device {
                    continue;
                }
                return duplicate_output(&adapter, &output, monitor);
            }
        }
    }
    Err(anyhow!("no DXGI output matches this monitor"))
}

fn duplicate_output(
    adapter: &IDXGIAdapter1,
    output: &windows::Win32::Graphics::Dxgi::IDXGIOutput,
    monitor: &Monitor,
) -> anyhow::Result<DxgiOutput> {
    unsafe {
        let mut device = None;
        let mut context = None;
        D3D11CreateDevice(
            adapter,
            D3D_DRIVER_TYPE_UNKNOWN,
            HMODULE::default(),
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            None,
            D3D11_SDK_VERSION,
            Some(&mut device),
            None,
            Some(&mut context),
        )?;
        let device = device.context("D3D11CreateDevice returned no device")?;
        let context = context.context("D3D11CreateDevice returned no context")?;
        let output: IDXGIOutput1 = output.cast()?;
        let duplication = output.DuplicateOutput(&device)?;
        let description = duplication.GetDesc();
        if !matches!(
            description.Rotation,
            DXGI_MODE_ROTATION_IDENTITY | DXGI_MODE_ROTATION_UNSPECIFIED
        ) {
            return Err(anyhow!("rotated DXGI output requires the GDI path"));
        }
        Ok(DxgiOutput {
            device,
            context,
            duplication,
            staging: None,
            width: monitor_width(monitor)?,
            height: monitor_height(monitor)?,
        })
    }
}

fn read_dxgi(output: &mut DxgiOutput, monitor: &Monitor) -> anyhow::Result<RawFrame> {
    unsafe {
        let mut info = DXGI_OUTDUPL_FRAME_INFO::default();
        let mut resource: Option<IDXGIResource> = None;
        output
            .duplication
            .AcquireNextFrame(1_000, &mut info, &mut resource)?;
        let _frame = AcquiredFrame(&output.duplication);
        let resource = resource.context("DXGI returned no desktop resource")?;
        let texture: ID3D11Texture2D = resource.cast()?;
        let mut description = D3D11_TEXTURE2D_DESC::default();
        texture.GetDesc(&mut description);
        let expected_width = monitor_width(monitor)?;
        let expected_height = monitor_height(monitor)?;
        if description.Width != expected_width || description.Height != expected_height {
            return Err(anyhow!("DXGI dimensions do not match the monitor"));
        }
        if output.staging.is_none()
            || output.width != description.Width
            || output.height != description.Height
        {
            let staging_description = D3D11_TEXTURE2D_DESC {
                Width: description.Width,
                Height: description.Height,
                MipLevels: 1,
                ArraySize: 1,
                Format: DXGI_FORMAT_B8G8R8A8_UNORM,
                SampleDesc: DXGI_SAMPLE_DESC {
                    Count: 1,
                    Quality: 0,
                },
                Usage: D3D11_USAGE_STAGING,
                BindFlags: 0,
                CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
                MiscFlags: 0,
            };
            let mut staging = None;
            output
                .device
                .CreateTexture2D(&staging_description, None, Some(&mut staging))?;
            output.staging = staging;
            output.width = description.Width;
            output.height = description.Height;
        }
        let staging = output
            .staging
            .as_ref()
            .context("staging texture was not created")?;
        output.context.CopyResource(staging, &texture);
        let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
        output
            .context
            .Map(staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))?;
        let _mapping = MappedTexture {
            context: &output.context,
            texture: staging,
        };
        if mapped.pData.is_null() {
            return Err(anyhow!("DXGI mapped a null staging buffer"));
        }
        let row_bytes = (description.Width as usize)
            .checked_mul(4)
            .context("DXGI row size overflow")?;
        if (mapped.RowPitch as usize) < row_bytes {
            return Err(anyhow!("DXGI row pitch is smaller than a row"));
        }
        let length = row_bytes
            .checked_mul(description.Height as usize)
            .context("DXGI image size overflow")?;
        let mut bgra = vec![0u8; length];
        for row in 0..description.Height as usize {
            let source = std::slice::from_raw_parts(
                mapped
                    .pData
                    .cast::<u8>()
                    .add(row * mapped.RowPitch as usize),
                row_bytes,
            );
            bgra[row * row_bytes..(row + 1) * row_bytes].copy_from_slice(source);
        }
        Ok(RawFrame {
            width: description.Width,
            height: description.Height,
            bgra,
            monitor: monitor.clone(),
        })
    }
}

struct AcquiredFrame<'a>(&'a IDXGIOutputDuplication);

impl Drop for AcquiredFrame<'_> {
    fn drop(&mut self) {
        unsafe {
            let _ = self.0.ReleaseFrame();
        }
    }
}

struct MappedTexture<'a> {
    context: &'a ID3D11DeviceContext,
    texture: &'a ID3D11Texture2D,
}

impl Drop for MappedTexture<'_> {
    fn drop(&mut self) {
        unsafe {
            self.context.Unmap(self.texture, 0);
        }
    }
}

fn capture_gdi(monitor: Monitor) -> anyhow::Result<RawFrame> {
    let width = monitor_width(&monitor)?;
    let height = monitor_height(&monitor)?;
    let width_i32 = i32::try_from(width)?;
    let height_i32 = i32::try_from(height)?;
    let length = (width as usize)
        .checked_mul(height as usize)
        .and_then(|pixels| pixels.checked_mul(4))
        .context("GDI image size overflow")?;
    unsafe {
        let driver = super::pipe::wide("DISPLAY");
        let device_name = super::pipe::wide(&monitor.device);
        let display = CreateDCW(
            PCWSTR(driver.as_ptr()),
            PCWSTR(device_name.as_ptr()),
            PCWSTR::null(),
            None,
        );
        if display.0.is_null() {
            return Err(windows::core::Error::from_win32().into());
        }
        let display = DisplayDc(display);
        let memory = CreateCompatibleDC(display.0);
        if memory.0.is_null() {
            return Err(windows::core::Error::from_win32().into());
        }
        let memory = DisplayDc(memory);
        let bitmap_info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width_i32,
                biHeight: -height_i32,
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                biSizeImage: u32::try_from(length)?,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bits = std::ptr::null_mut();
        let bitmap = CreateDIBSection(
            memory.0,
            &bitmap_info,
            DIB_RGB_COLORS,
            &mut bits,
            HANDLE::default(),
            0,
        )?;
        let bitmap = Bitmap(bitmap);
        if bits.is_null() {
            return Err(anyhow!("CreateDIBSection returned no pixels"));
        }
        let previous = SelectObject(memory.0, bitmap.0);
        if previous.0.is_null() || previous.0 as isize == -1 {
            return Err(windows::core::Error::from_win32().into());
        }
        let result = BitBlt(
            memory.0,
            0,
            0,
            width_i32,
            height_i32,
            display.0,
            monitor.rect.left,
            monitor.rect.top,
            SRCCOPY | CAPTUREBLT,
        );
        let _ = SelectObject(memory.0, previous);
        result?;
        if !GdiFlush().as_bool() {
            return Err(windows::core::Error::from_win32().into());
        }
        let bgra = std::slice::from_raw_parts(bits.cast::<u8>(), length).to_vec();
        Ok(RawFrame {
            width,
            height,
            bgra,
            monitor,
        })
    }
}

struct DisplayDc(HDC);

impl Drop for DisplayDc {
    fn drop(&mut self) {
        unsafe {
            let _ = DeleteDC(self.0);
        }
    }
}

struct Bitmap(HBITMAP);

impl Drop for Bitmap {
    fn drop(&mut self) {
        unsafe {
            let _ = DeleteObject(self.0);
        }
    }
}

fn monitor_width(monitor: &Monitor) -> anyhow::Result<u32> {
    u32::try_from(monitor.rect.right - monitor.rect.left).context("monitor width is invalid")
}

fn monitor_height(monitor: &Monitor) -> anyhow::Result<u32> {
    u32::try_from(monitor.rect.bottom - monitor.rect.top).context("monitor height is invalid")
}
