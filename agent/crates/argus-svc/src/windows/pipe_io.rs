use std::fs::File;
use std::io::{self, Read, Write};
use std::os::windows::io::{AsRawHandle, RawHandle};

use windows::core::PCWSTR;
use windows::Win32::Foundation::{CloseHandle, ERROR_IO_PENDING, HANDLE};
use windows::Win32::Storage::FileSystem::{ReadFile, WriteFile};
use windows::Win32::System::Pipes::ConnectNamedPipe;
use windows::Win32::System::Threading::CreateEventW;
use windows::Win32::System::IO::{GetOverlappedResult, OVERLAPPED};

pub struct PipeStream(File);

impl PipeStream {
    pub fn new(file: File) -> Self {
        Self(file)
    }

    pub fn try_clone(&self) -> io::Result<Self> {
        Ok(Self(self.0.try_clone()?))
    }

    fn handle(&self) -> HANDLE {
        HANDLE(self.0.as_raw_handle())
    }
}

impl AsRawHandle for PipeStream {
    fn as_raw_handle(&self) -> RawHandle {
        self.0.as_raw_handle()
    }
}

impl Read for PipeStream {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        read(self, buffer)
    }
}

impl Read for &PipeStream {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        read(self, buffer)
    }
}

impl Write for PipeStream {
    fn write(&mut self, buffer: &[u8]) -> io::Result<usize> {
        write(self, buffer)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

impl Write for &PipeStream {
    fn write(&mut self, buffer: &[u8]) -> io::Result<usize> {
        write(self, buffer)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

pub fn connect_named_pipe(handle: HANDLE) -> windows::core::Result<()> {
    let event = Event::new()?;
    let mut overlapped = overlapped(&event);
    let mut transferred = 0;
    let result = unsafe { ConnectNamedPipe(handle, Some(&mut overlapped)) };
    complete(handle, &overlapped, &mut transferred, result).map(|_| ())
}

fn read(stream: &PipeStream, buffer: &mut [u8]) -> io::Result<usize> {
    let handle = stream.handle();
    operate(handle, |overlapped, transferred| unsafe {
        ReadFile(handle, Some(buffer), Some(transferred), Some(overlapped))
    })
}

fn write(stream: &PipeStream, buffer: &[u8]) -> io::Result<usize> {
    let handle = stream.handle();
    operate(handle, |overlapped, transferred| unsafe {
        WriteFile(handle, Some(buffer), Some(transferred), Some(overlapped))
    })
}

fn operate(
    handle: HANDLE,
    operation: impl FnOnce(*mut OVERLAPPED, *mut u32) -> windows::core::Result<()>,
) -> io::Result<usize> {
    let event = Event::new().map_err(io::Error::other)?;
    let mut overlapped = overlapped(&event);
    let mut transferred = 0;
    let result = operation(&mut overlapped, &mut transferred);
    complete(handle, &overlapped, &mut transferred, result)
        .map(|transferred| transferred as usize)
        .map_err(io::Error::other)
}

fn complete(
    handle: HANDLE,
    overlapped: &OVERLAPPED,
    transferred: &mut u32,
    result: windows::core::Result<()>,
) -> windows::core::Result<u32> {
    match result {
        Ok(()) => Ok(*transferred),
        Err(error) if error.code() == ERROR_IO_PENDING.to_hresult() => unsafe {
            GetOverlappedResult(handle, overlapped, transferred, true).map(|()| *transferred)
        },
        Err(error) => Err(error),
    }
}

fn overlapped(event: &Event) -> OVERLAPPED {
    OVERLAPPED {
        hEvent: event.0,
        ..OVERLAPPED::default()
    }
}

struct Event(HANDLE);

impl Event {
    fn new() -> windows::core::Result<Self> {
        unsafe { CreateEventW(None, true, false, PCWSTR::null()) }.map(Self)
    }
}

impl Drop for Event {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}

#[cfg(test)]
mod tests {
    use std::os::windows::io::FromRawHandle;
    use std::thread;

    use uuid::Uuid;
    use windows::Win32::Foundation::{
        ERROR_PIPE_CONNECTED, GENERIC_READ, GENERIC_WRITE, INVALID_HANDLE_VALUE,
    };
    use windows::Win32::Storage::FileSystem::{
        CreateFileW, FILE_FLAG_OVERLAPPED, FILE_SHARE_MODE, OPEN_EXISTING, PIPE_ACCESS_DUPLEX,
    };
    use windows::Win32::System::Pipes::{
        CreateNamedPipeW, PIPE_READMODE_BYTE, PIPE_REJECT_REMOTE_CLIENTS, PIPE_TYPE_BYTE, PIPE_WAIT,
    };

    use super::*;

    #[test]
    fn duplex_pipe_reads_and_writes_concurrently() {
        let name = format!(r"\\.\pipe\argus-pipe-io-test-{}", Uuid::now_v7());
        let name: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
        let server = unsafe {
            CreateNamedPipeW(
                PCWSTR(name.as_ptr()),
                PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                1,
                4096,
                4096,
                0,
                None,
            )
        };
        assert_ne!(server, INVALID_HANDLE_VALUE);

        let server = server.0 as usize;
        let server_thread = thread::spawn(move || {
            let server = HANDLE(server as *mut std::ffi::c_void);
            if let Err(error) = connect_named_pipe(server) {
                assert_eq!(error.code(), ERROR_PIPE_CONNECTED.to_hresult());
            }
            let stream = PipeStream::new(unsafe { File::from_raw_handle(server.0) });
            let mut reader = stream.try_clone().unwrap();
            let read = thread::spawn(move || {
                let mut request = [0; 5];
                reader.read_exact(&mut request).unwrap();
                request
            });
            let mut writer = stream;
            writer.write_all(b"ready").unwrap();
            assert_eq!(read.join().unwrap(), *b"hello");
        });

        let client = unsafe {
            CreateFileW(
                PCWSTR(name.as_ptr()),
                GENERIC_READ.0 | GENERIC_WRITE.0,
                FILE_SHARE_MODE(0),
                None,
                OPEN_EXISTING,
                FILE_FLAG_OVERLAPPED,
                HANDLE::default(),
            )
        }
        .unwrap();
        let stream = PipeStream::new(unsafe { File::from_raw_handle(client.0) });
        let mut reader = stream.try_clone().unwrap();
        let read = thread::spawn(move || {
            let mut response = [0; 5];
            reader.read_exact(&mut response).unwrap();
            response
        });
        let mut writer = stream;
        writer.write_all(b"hello").unwrap();
        assert_eq!(read.join().unwrap(), *b"ready");
        server_thread.join().unwrap();
    }
}
