"""Bounded, process local protection around optional provider calls."""

import threading
import time

import httpx


class CircuitBreaker:
    def __init__(self, threshold=3, cooldown=30, clock=time.monotonic):
        self.threshold, self.cooldown, self.clock = threshold, cooldown, clock
        self.lock = threading.Lock()
        self.failures, self.open_until, self.probing = 0, 0.0, False

    def call(self, operation):
        with self.lock:
            now = self.clock()
            if self.open_until and (now < self.open_until or self.probing):
                raise RuntimeError("Provider circuit is open")
            if self.open_until:
                self.probing = True
        try:
            result = operation()
        except (httpx.RequestError, httpx.HTTPStatusError) as error:
            status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else 0
            with self.lock:
                if status == 0 or status == 429 or status >= 500:
                    self.failures += 1
                    if self.failures >= self.threshold or self.probing:
                        self.open_until = self.clock() + self.cooldown
                else:
                    self.failures, self.open_until = 0, 0
                self.probing = False
            raise
        except Exception:
            with self.lock:
                self.probing = False
            raise
        with self.lock:
            self.failures, self.open_until, self.probing = 0, 0, False
        return result


_mistral = CircuitBreaker()


def mistral_post(url, **kwargs):
    def send():
        response = httpx.post(url, **kwargs)
        response.raise_for_status()
        return response

    return _mistral.call(send)
