"""Let an idle task wake when the host descriptor of a parked guest wait becomes ready.

select, poll, kevent, socket, pipe and wait4 calls park their guest thread and look again at a
fixed tick (5 to 20 ms). The idle wait in arm64_task_link slept to that tick even when the data
had already come. A Recheck names the host descriptors its wait depends on, so the same idle
wait can watch them too.

A ready descriptor proves nothing here. It only runs the wait's own check early, which is the
same function its tick runs, so results, errors and edges are decided where they always were.
The ticks stay. LUMENWING_READY_WAITS=0 turns the early wakes off.
"""
import os


class Recheck:
    """An on_timeout function plus sources(), which gives (readers, writers) as they are now."""
    __slots__ = ('poll', 'sources', 'quiet_until')

    def __init__(self, poll, sources):
        self.poll = poll
        self.sources = sources
        self.quiet_until = 0

    def __call__(self, thread):
        return self.poll(thread)


def _number(handle):
    if getattr(handle, 'closed', False):
        return None
    try:
        value = handle if isinstance(handle, int) else handle.fileno()
    except (OSError, ValueError):
        return None
    return value if isinstance(value, int) and value >= 0 else None


def waiting(kernel, now):
    """[(thread, recheck, readers, writers)] for each parked wait with an open host descriptor."""
    if os.environ.get('LUMENWING_READY_WAITS') == '0':
        return []
    found = []
    for thread in list(kernel.threads.values()):
        check = getattr(thread, 'on_timeout', None)
        if type(check) is not Recheck or thread.state != 'blocked' or now < check.quiet_until:
            continue
        try:
            readers, writers = check.sources()
        except OSError:
            continue  # the wait's own tick reports it
        readers = [n for n in map(_number, readers) if n is not None]
        writers = [n for n in map(_number, writers) if n is not None]
        if readers or writers:
            found.append((thread, check, readers, writers))
    return found


def select_ready(select_fds, readers, writers, waits, pause):
    """The idle wait itself. Returns the entries of waits whose descriptor is ready."""
    if not waits:
        select_fds(readers, writers, [], pause)
        return []
    try:
        ready = select_fds([*readers, *(n for w in waits for n in w[2])],
                           [*writers, *(n for w in waits for n in w[3])], [], pause)
    except (OSError, ValueError):
        # One of the added descriptors cannot be waited for. Wait as before; the tick finds it.
        select_fds(readers, writers, [], pause)
        return []
    readable = {n for n in ready[0] if isinstance(n, int)}
    writable = {n for n in ready[1] if isinstance(n, int)}
    return [w for w in waits if not readable.isdisjoint(w[2]) or not writable.isdisjoint(w[3])]


def recheck(ready):
    """Run the ready waits' own checks, in thread order as an expired tick does."""
    for thread, check, _, _ in ready:
        if thread.state != 'blocked' or thread.on_timeout is not check:
            continue
        check(thread)
        if thread.state == 'blocked' and thread.on_timeout is check and thread.deadline is not None:
            # The host calls it ready and the guest call does not (an edge already taken, say).
            # Leave it to its tick, so a level that stays ready cannot spin the host CPU.
            check.quiet_until = thread.deadline
