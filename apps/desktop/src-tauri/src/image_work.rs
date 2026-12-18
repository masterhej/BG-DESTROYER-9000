//! Coordinates exclusive preview work with bounded concurrent batch pipelines.

use std::sync::{Condvar, Mutex};

use bg_inference::InferenceCancellation;

/// Serializes preview/thumbnail/estimate work against bounded batch pipelines
/// through one persistent process-wide gate so changing batch IO concurrency
/// can never bypass an in-flight preview or active batch job.
pub struct ImageWorkCoordinator {
    state: Mutex<CoordinatorState>,
    waiters: Condvar,
}

struct CoordinatorState {
    preview_active: bool,
    active_batch_slots: usize,
    batch_limit: usize,
}

pub struct PreviewWorkGuard<'a> {
    coordinator: &'a ImageWorkCoordinator,
}

pub struct BatchWorkGuard<'a> {
    coordinator: &'a ImageWorkCoordinator,
}

pub struct BatchConcurrencyGuard<'a> {
    coordinator: &'a ImageWorkCoordinator,
    previous_limit: usize,
}

impl Drop for PreviewWorkGuard<'_> {
    fn drop(&mut self) {
        let mut guard = self
            .coordinator
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        guard.preview_active = false;
        self.coordinator.waiters.notify_all();
    }
}

impl Drop for BatchWorkGuard<'_> {
    fn drop(&mut self) {
        let mut guard = self
            .coordinator
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        guard.active_batch_slots = guard.active_batch_slots.saturating_sub(1);
        self.coordinator.waiters.notify_all();
    }
}

impl Drop for BatchConcurrencyGuard<'_> {
    fn drop(&mut self) {
        let mut guard = self
            .coordinator
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        guard.batch_limit = self.previous_limit;
        self.coordinator.waiters.notify_all();
    }
}

impl ImageWorkCoordinator {
    pub fn with_io_concurrency(io_concurrency: usize) -> Self {
        Self {
            state: Mutex::new(CoordinatorState {
                preview_active: false,
                active_batch_slots: 0,
                batch_limit: io_concurrency.clamp(1, 4),
            }),
            waiters: Condvar::new(),
        }
    }

    pub fn set_batch_io_concurrency(
        &self,
        io_concurrency: usize,
    ) -> Result<BatchConcurrencyGuard<'_>, String> {
        let mut guard = self
            .state
            .lock()
            .map_err(|_| "the image worker is unavailable after an internal failure".to_owned())?;
        let previous_limit = guard.batch_limit;
        guard.batch_limit = io_concurrency.clamp(1, 4);
        self.waiters.notify_all();
        Ok(BatchConcurrencyGuard {
            coordinator: self,
            previous_limit,
        })
    }

    pub fn lock_for_preview(&self) -> Result<PreviewWorkGuard<'_>, String> {
        let mut guard = self
            .state
            .lock()
            .map_err(|_| "the image worker is unavailable after an internal failure".to_owned())?;
        while guard.preview_active || guard.active_batch_slots > 0 {
            guard = self.waiters.wait(guard).map_err(|_| {
                "the image worker is unavailable after an internal failure".to_owned()
            })?;
        }
        guard.preview_active = true;
        Ok(PreviewWorkGuard { coordinator: self })
    }

    pub fn acquire_batch_slot(
        &self,
        cancellation: &InferenceCancellation,
    ) -> Result<Option<BatchWorkGuard<'_>>, String> {
        let mut guard = self
            .state
            .lock()
            .map_err(|_| "the image worker is unavailable after an internal failure".to_owned())?;
        loop {
            if cancellation.is_cancelled() {
                return Ok(None);
            }
            if !guard.preview_active && guard.active_batch_slots < guard.batch_limit {
                guard.active_batch_slots += 1;
                return Ok(Some(BatchWorkGuard { coordinator: self }));
            }
            let (next, _) = self
                .waiters
                .wait_timeout(guard, std::time::Duration::from_millis(5))
                .map_err(|_| {
                    "the image worker is unavailable after an internal failure".to_owned()
                })?;
            guard = next;
        }
    }
}

#[cfg(test)]
mod tests {
    use std::sync::{Arc, mpsc};

    use super::*;

    #[test]
    fn preview_and_batch_slots_are_bounded() {
        let coordinator = ImageWorkCoordinator::with_io_concurrency(2);
        let first = coordinator
            .acquire_batch_slot(&InferenceCancellation::default())
            .expect("first slot")
            .expect("not cancelled");
        let second = coordinator
            .acquire_batch_slot(&InferenceCancellation::default())
            .expect("second slot")
            .expect("not cancelled");
        drop(first);
        drop(second);
        coordinator.lock_for_preview().expect("preview acquired");
    }

    #[test]
    fn concurrency_update_still_respects_an_active_preview() {
        let coordinator = Arc::new(ImageWorkCoordinator::with_io_concurrency(1));
        let preview = coordinator.lock_for_preview().expect("hold preview");
        let _concurrency = coordinator
            .set_batch_io_concurrency(2)
            .expect("raise batch limit");
        let (tx, rx) = mpsc::channel();
        let worker_coordinator = Arc::clone(&coordinator);
        let handle = std::thread::spawn(move || {
            let slot = worker_coordinator
                .acquire_batch_slot(&InferenceCancellation::default())
                .expect("acquire slot")
                .expect("not cancelled");
            tx.send(()).expect("notify acquired");
            drop(slot);
        });
        assert!(
            rx.recv_timeout(std::time::Duration::from_millis(25))
                .is_err(),
            "batch slot must wait until the active preview finishes"
        );
        drop(preview);
        rx.recv_timeout(std::time::Duration::from_secs(1))
            .expect("batch slot should acquire once preview releases");
        handle.join().expect("join worker");
    }
}
