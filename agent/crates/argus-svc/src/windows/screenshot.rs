//! Screenshot scheduling, privacy blanking, WebP encoding, and helper submission.

use std::time::Duration;

use argus_core::privacy::PrivacyFilter;
use argus_core::protocol::UploadTrigger;
use argus_core::screenshot_schedule::{ScreenshotSchedule, Trigger};
use chrono::Utc;
use sha2::{Digest, Sha256};
use uuid::Uuid;
use windows::Win32::Foundation::RECT;

use crate::control::StopSignal;
use crate::pipe_protocol::{RequestTrigger, ScreenshotMetadata, MAX_PAYLOAD_BYTES};

use super::capture::{CaptureEngine, RawFrame};
use super::context::{interactive_desktop, PrivacyDecision};
use super::helper::{HelperClient, HelperControl};

pub fn run(
    mut client: HelperClient,
    client_session_id: Uuid,
    stop: StopSignal,
) -> anyhow::Result<()> {
    let mut engine = CaptureEngine::default();
    let mut config = client.config();
    let mut schedule = config
        .as_ref()
        .map(|config| ScreenshotSchedule::new(config.screenshot_interval_s));
    let mut filter = config
        .as_ref()
        .map(|config| PrivacyFilter::new(&config.privacy));
    let mut alert = false;
    let mut manual = false;
    let mut was_active = false;

    while !stop.is_stopped() {
        while let Some(control) = client.next_control(Duration::ZERO) {
            match control {
                HelperControl::Config(updated) => {
                    let new_schedule = ScreenshotSchedule::new(updated.screenshot_interval_s);
                    filter = Some(PrivacyFilter::new(&updated.privacy));
                    schedule = Some(new_schedule);
                    config = Some(updated);
                }
                HelperControl::Capture(request) => match request.trigger {
                    RequestTrigger::Alert => alert = true,
                    RequestTrigger::Manual => manual = true,
                },
            }
        }

        if !interactive_desktop() {
            was_active = false;
            alert = false;
            manual = false;
            stop.wait(Duration::from_millis(250));
            continue;
        }
        let now = Utc::now();
        if !was_active {
            if let Some(schedule) = schedule.as_mut() {
                schedule.reset(now);
            }
            was_active = true;
        }
        let Some(current_config) = config.as_ref() else {
            stop.wait(Duration::from_millis(100));
            continue;
        };
        let Some(current_schedule) = schedule.as_mut() else {
            continue;
        };
        let scheduled = current_schedule.poll(now, alert);
        alert = false;
        let trigger = match scheduled {
            Some(Trigger::Interval) => {
                manual = false;
                Some(UploadTrigger::Interval)
            }
            Some(Trigger::Alert) => {
                manual = false;
                Some(UploadTrigger::Alert)
            }
            None if manual => {
                manual = false;
                Some(UploadTrigger::Manual)
            }
            None => None,
        };
        let Some(trigger) = trigger else {
            stop.wait(Duration::from_millis(100));
            continue;
        };

        let decision = filter
            .as_ref()
            .map(|filter| super::context::decision(current_config, filter))
            .unwrap_or_else(PrivacyDecision::allow);
        let taken_at = Utc::now();
        match engine.capture_all() {
            Ok(batch) => {
                for _ in 0..batch.failures {
                    client.note_capture_failure();
                }
                for outcome in batch.captures {
                    if outcome.dxgi_fell_back {
                        client.note_dxgi_fallback();
                    }
                    let mut frame = outcome.frame;
                    if !valid_frame(&frame) {
                        client.note_capture_failure();
                        continue;
                    }
                    if decision.private && blank_private_region(&mut frame, &decision) {
                        client.note_privacy_blank();
                        tracing::debug!(
                            monitor = frame.monitor.index,
                            "private screenshot region blanked"
                        );
                    }
                    match encode(&frame) {
                        Ok(payload) if payload.len() <= MAX_PAYLOAD_BYTES => {
                            let metadata = ScreenshotMetadata {
                                capture_id: Uuid::now_v7(),
                                client_session_id,
                                taken_at,
                                monitor: frame.monitor.index,
                                trigger,
                                width: frame.width,
                                height: frame.height,
                                backend: outcome.backend,
                                size: payload.len() as u64,
                                sha256: format!("{:x}", Sha256::digest(&payload)),
                            };
                            tracing::debug!(
                                capture_id = %metadata.capture_id,
                                monitor = metadata.monitor,
                                backend = ?metadata.backend,
                                trigger = ?metadata.trigger,
                                width = metadata.width,
                                height = metadata.height,
                                size = metadata.size,
                                "screenshot submitted"
                            );
                            client.submit_screenshot(metadata, payload);
                        }
                        Ok(_) => {
                            tracing::warn!("encoded screenshot exceeds the server payload limit");
                            client.note_capture_failure();
                        }
                        Err(error) => {
                            tracing::warn!(%error, "could not encode screenshot as WebP");
                            client.note_capture_failure();
                        }
                    }
                }
            }
            Err(error) => {
                tracing::warn!(%error, "could not enumerate capture monitors");
                client.note_capture_failure();
            }
        }
        stop.wait(Duration::from_millis(50));
    }
    client.shutdown();
    Ok(())
}

fn valid_frame(frame: &RawFrame) -> bool {
    if frame.width == 0 || frame.height == 0 {
        return false;
    }
    (frame.width as usize)
        .checked_mul(frame.height as usize)
        .and_then(|pixels| pixels.checked_mul(4))
        == Some(frame.bgra.len())
}

fn blank_private_region(frame: &mut RawFrame, decision: &PrivacyDecision) -> bool {
    if decision.blank_all {
        gray(frame, 0, 0, frame.width, frame.height);
        return true;
    }
    let Some(window) = decision.window_rect else {
        gray(frame, 0, 0, frame.width, frame.height);
        return true;
    };
    let monitor = frame.monitor.rect;
    let intersection = RECT {
        left: window.left.max(monitor.left),
        top: window.top.max(monitor.top),
        right: window.right.min(monitor.right),
        bottom: window.bottom.min(monitor.bottom),
    };
    if intersection.right <= intersection.left || intersection.bottom <= intersection.top {
        return false;
    }
    let relative = RECT {
        left: intersection.left - monitor.left,
        top: intersection.top - monitor.top,
        right: intersection.right - monitor.left,
        bottom: intersection.bottom - monitor.top,
    };
    let coordinates = (|| {
        Some((
            u32::try_from(relative.left).ok()?,
            u32::try_from(relative.top).ok()?,
            u32::try_from(relative.right).ok()?,
            u32::try_from(relative.bottom).ok()?,
        ))
    })();
    let Some((left, top, right, bottom)) = coordinates else {
        gray(frame, 0, 0, frame.width, frame.height);
        return true;
    };
    if left >= right || top >= bottom || right > frame.width || bottom > frame.height {
        gray(frame, 0, 0, frame.width, frame.height);
        return true;
    }
    gray(frame, left, top, right - left, bottom - top);
    true
}

fn gray(frame: &mut RawFrame, x: u32, y: u32, width: u32, height: u32) {
    for row in y..y + height {
        for column in x..x + width {
            let offset = (row as usize * frame.width as usize + column as usize) * 4;
            frame.bgra[offset] = 128;
            frame.bgra[offset + 1] = 128;
            frame.bgra[offset + 2] = 128;
            frame.bgra[offset + 3] = 255;
        }
    }
}

fn encode(frame: &RawFrame) -> anyhow::Result<Vec<u8>> {
    let mut rgba = Vec::with_capacity(frame.bgra.len());
    for pixel in frame.bgra.as_chunks::<4>().0 {
        rgba.extend_from_slice(&[pixel[2], pixel[1], pixel[0], 255]);
    }
    let encoder = webp::Encoder::from_rgba(&rgba, frame.width, frame.height);
    Ok(encoder.encode(70.0).to_vec())
}
