"""Wait for genuine native Metal completion without parking the guest scheduler."""
import guest_clock as guest_time
import time


POLL_NS = 1_000_000


def wait_for_completion(kernel, pc, handle, timeout_ms, native_wait, native_status,
                        failed=None):
    """Block only the calling guest thread; every native wait has a 1 ms bound.

    Another guest thread may need to commit an earlier command buffer or signal
    an event before this command can complete. A blocking ctypes wait on the
    emulator's only CPU thread prevents that work from ever running.
    """
    deadline = guest_time.monotonic_ns() + timeout_ms * 1_000_000 if timeout_ms else None

    def result():
        if native_wait(handle, 1):
            return 1
        if native_status(handle) == 5:
            if failed is not None:
                failed()
            return 0
        if deadline is not None and guest_time.monotonic_ns() >= deadline:
            return 0
        return None

    value = result()
    if value is not None:
        kernel.bsd_finish(pc, value, False)
        return

    def poll(thread):
        value = result()
        if value is not None:
            kernel.wake(thread, value, False)
        else:
            thread.deadline = next_poll()

    def next_poll():
        now = guest_time.monotonic_ns()
        return min(now + POLL_NS, deadline) if deadline is not None else now + POLL_NS

    kernel.block(pc, dict(on='metal_command_buffer', handle=handle), next_poll(), poll)
