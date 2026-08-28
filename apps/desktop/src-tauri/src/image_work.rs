//! Coordinates exclusive preview work with bounded concurrent batch pipelines.

use std::sync::{Condvar, Mutex, MutexGuard};

use bg_inference::InferenceCancellation;

/// Serializes preview/thumbnail/estimate work against bounded batch pipelines.
pub struct ImageWorkCoordinator {
    exclusive: Mutex<()>,
    batch_slots: BatchSlotPool,
}

struct BatchSlotPool {
    available: Mutex<usize>,
    waiters: Condvar,
    capacity: usize,
}

pub struct PreviewWorkGuard<'a> {
    _exclusive: MutexGuard<'a, ()>,
    _batch_slots: Vec<BatchSlotLease<'a>>,
}

pub struct BatchWorkGuard<'a> {
    _pool: &'a BatchSlotPool,
    _leased: BatchSlotLease<'a>,
}

struct BatchSlotLease<'a> {
    pool: &'a BatchSlotPool,
}

impl<'a> Drop for BatchSlotLease<'a> {
    fn drop(&mut self) {
        let mut available = self
            .pool
            .available
            .lock()
            .expect("batch slot pool lock should not be poisoned");
        *available += 1;
        self.pool.waiters.notify_one();
    }
}

impl BatchSlotPool {
    fn new(capacity: usize) -> Self {
        Self {
            available: Mutex::new(capacity),
            waiters: Condvar::new(),
            capacity,
        }
    }

    fn acquire_all<'a>(&'a self) -> Vec<BatchSlotLease<'a>> {
        let mut guard = self
            .available
            .lock()
            .expect("batch slot pool lock should not be poisoned");
        while *guard != self.capacity {
            guard = self
                .waiters
                .wait(guard)
                .expect("batch slot pool lock should not be poisoned");
        }
        *guard = 0;
        (0..self.capacity)
            .map(|_| BatchSlotLease { pool: self })
            .collect()
    }

    fn try_acquire<'a>(
        &'a self,
        cancellation: &InferenceCancellation,
    ) -> Result<Option<BatchSlotLease<'a>>, String> {
        let mut guard = self
            .available
            .lock()
            .map_err(|_| "the image worker is unavailable after an internal failure".to_owned())?;
        loop {
            if cancellation.is_cancelled() {
                return Ok(None);
            }
            if *guard > 0 {
                *guard -= 1;
                return Ok(Some(BatchSlotLease { pool: self }));
            }
            guard = self
                .waiters
                .wait_timeout(guard, std::time::Duration::from_millis(5))
                .expect("batch slot pool lock should not be poisoned")
                .0;
        }
    }
}

impl ImageWorkCoordinator {
    pub fn with_io_concurrency(io_concurrency: usize) -> Self {
        let io_concurrency = io_concurrency.clamp(1, 4);
        Self {
            exclusive: Mutex::new(()),
            batch_slots: BatchSlotPool::new(io_concurrency),
        }
    }

    pub fn lock_for_preview(&self) -> Result<PreviewWorkGuard<'_>, String> {
        let exclusive = self
            .exclusive
            .lock()
            .map_err(|_| "the image worker is unavailable after an internal failure".to_owned())?;
        let batch_slots = self.batch_slots.acquire_all();
        Ok(PreviewWorkGuard {
            _exclusive: exclusive,
            _batch_slots: batch_slots,
        })
    }

    pub fn acquire_batch_slot(
        &self,
        cancellation: &InferenceCancellation,
    ) -> Result<Option<BatchWorkGuard<'_>>, String> {
        Ok(self
            .batch_slots
            .try_acquire(cancellation)?
            .map(|_leased| BatchWorkGuard {
                _pool: &self.batch_slots,
                _leased,
            }))
    }
}

#[cfg(test)]
mod tests {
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
}
