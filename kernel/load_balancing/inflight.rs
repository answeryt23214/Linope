use crate::{KernelError, Result};
pub struct InflightLimit {
    pub minimum: usize,
    pub maximum: usize,
    pub queue_size: f64,
    pub smoothing: f64,
    pub rtt_tolerance: f64,
    limit: f64,
    long_rtt: f64,
    short_rtt: f64,
}
impl InflightLimit {
    pub fn new(minimum: usize, maximum: usize) -> Result<Self> {
        if minimum < 1 {
            return Err(KernelError::value("minimum must be at least 1"));
        }
        if maximum < minimum {
            return Err(KernelError::value("maximum cannot be under minimum"));
        }
        Ok(Self {
            minimum,
            maximum,
            queue_size: 4.,
            smoothing: 0.2,
            rtt_tolerance: 1.5,
            limit: maximum as f64,
            long_rtt: 0.,
            short_rtt: 0.,
        })
    }
    pub fn current(&self) -> usize {
        (self.limit as usize).clamp(self.minimum, self.maximum)
    }
    pub fn set_maximum(&mut self, maximum: usize) {
        let maximum = maximum.max(self.minimum);
        self.limit = if maximum > self.maximum {
            maximum as f64
        } else {
            self.limit.min(maximum as f64)
        };
        self.maximum = maximum;
    }
    pub fn sample(&mut self, rtt: f64, inflight: usize) -> usize {
        if rtt <= 0. {
            return self.current();
        }
        if self.long_rtt == 0. {
            self.long_rtt = rtt;
            self.short_rtt = rtt;
            return self.current();
        }
        self.short_rtt = self.short_rtt * 0.5 + rtt * 0.5;
        if (inflight as f64) < (self.current() as f64 / 2.).max(1.) {
            return self.current();
        }
        self.long_rtt = self.long_rtt * 0.95 + rtt * 0.05;
        let gradient = (self.rtt_tolerance * self.long_rtt / self.short_rtt).clamp(0.5, 1.);
        let proposed = self.limit * gradient + self.queue_size;
        self.limit = (self.limit * (1. - self.smoothing) + proposed * self.smoothing)
            .clamp(self.minimum as f64, self.maximum as f64);
        self.current()
    }
}
