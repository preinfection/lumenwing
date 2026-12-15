"""Owner-backed Mach semaphores over the existing ordered task links.

The semaphore stays in the creating kernel. Copies carry ordinary send-right
credits; requests, wakeups and death use the same transport as Mach messages.
No count is copied to a peer. Deadlines use the run's existing guest clock.
Contract: XNU osfmk/kern/sync_sema.c (wait registration precedes signal).
"""
import guest_clock as clock

SUCCESS, INVALID_ARGUMENT, INVALID_NAME = 0, 4, 15
TERMINATED, TIMED_OUT, SHORTAGE = 37, 49, 3


def retire_unused(kernel, port, name=None):
    """The last send right and last blocked operation release the object."""
    if (port['kind']!='semaphore' or not port.get('active',True) or port.get('link') or port.get('urefs',0)>0
            or port.get('transit_refs',0)>0 or port.get('waiters')): return
    if name is None:
        name=next((n for n,p in kernel.ports.items() if p is port),None)
    if name is not None and kernel.ports.get(name) is port:
        kernel.destroy_semaphore(port)
        kernel.remove_port(name,port)


class Waiter:
    def __init__(self, identity, deadline, completion):
        self.identity = identity
        self.deadline = deadline
        self.semaphore_completion = completion


class Semaphores:
    LIMIT = 65536

    def __init__(self, world):
        self.world = world
        self.kernel = world.kernel
        self.serial = 0
        self.outgoing = {}
        self.incoming = {}
        self.waits = {}

    def request(self, port, operation, fields, ready, done):
        """Return cancellation; completion may be synchronous for a local port."""
        link = port.get('link')
        if link is None:
            return self.local(port, operation, fields, ready, done)
        if link.closed:
            done(TERMINATED)
            return lambda: None
        if port.get('remote') is None:
            raise ValueError('Semaphore proxy has no bound owner')
        if len(self.outgoing) >= self.LIMIT:
            done(SHORTAGE)
            return lambda: None
        self.serial += 1
        key = (link, self.serial)
        self.outgoing[key] = (ready, done)
        link.send('semaphore', 'request', key[1], port['remote'], operation, fields)

        def cancel(result=None):
            # A wait-and-signal failure must race at the owner with a real
            # wakeup: keep the response slot until that race is resolved.
            if result is not None:
                if key in self.outgoing and not link.closed:
                    link.send('semaphore', 'cancel', key[1], result)
            elif self.outgoing.pop(key, None) is not None and not link.closed:
                link.send('semaphore', 'cancel', key[1])
        return cancel

    def local(self, port, operation, fields, ready, done):
        self.poll()
        k = self.kernel
        if not port.get('active', True):
            done(TERMINATED)
            return lambda: None
        if operation == 'signal':
            identity, everyone, prepost = fields
            done(k.signal_port(port, identity, everyone, prepost=prepost))
            retire_unused(k,port)
            return lambda: None
        if operation != 'wait':
            raise ValueError('Unknown cross-task semaphore operation')
        identity, deadline, noblock = fields
        if port['value'] > 0:
            port['value'] -= 1
            done(SUCCESS)
            retire_unused(k,port)
            return lambda: None
        if noblock or (deadline is not None and deadline <= clock.monotonic_ns()):
            done(TIMED_OUT)
            return lambda: None
        if len(self.waits) >= self.LIMIT:
            done(SHORTAGE)
            return lambda: None
        waiter = Waiter(identity, deadline, None)

        def finish(value):
            if self.waits.pop(waiter, None) is not None:
                waiter.semaphore_completion = None
                done(value)
                retire_unused(k,port)
        waiter.semaphore_completion = finish
        self.waits[waiter] = port
        port['waiters'].append(waiter)

        def cancel(result=None):
            if waiter in self.waits:
                port['waiters'].remove(waiter)
                if result is None:
                    self.waits.pop(waiter)
                    waiter.semaphore_completion = None
                    retire_unused(k,port)
                else: waiter.semaphore_completion(result)
        ready()
        return cancel

    def poll(self):
        if not self.waits:
            return
        now = clock.monotonic_ns()
        for waiter, port in list(self.waits.items()):
            if waiter.deadline is not None and waiter.deadline <= now:
                port['waiters'].remove(waiter)
                waiter.semaphore_completion(TIMED_OUT)

    def next_deadline(self):
        deadlines = [w.deadline for w in self.waits if w.deadline is not None]
        return min(deadlines) if deadlines else None

    def dispatch(self, link, form, serial, *args):
        key = (link, serial)
        if form in ('ready', 'done'):
            pending = self.outgoing.get(key)
            if pending is not None:
                if form == 'ready':
                    pending[0]()
                else:
                    del self.outgoing[key]
                    pending[1](args[0])
            return
        if form == 'cancel':
            cancel = self.incoming.get(key) if args else self.incoming.pop(key, None)
            if cancel is not None:
                cancel(*args)
            return
        if form != 'request' or len(args) != 3:
            raise ValueError('Malformed cross-task semaphore request')
        if key in self.incoming:
            raise ValueError('Duplicate cross-task semaphore request')
        if len(self.incoming) >= self.LIMIT:
            link.send('semaphore', 'done', serial, SHORTAGE)
            return
        name, operation, fields = args
        port, error = self.kernel.semaphore_port(name)
        if error or port.get('link') is link:
            link.send('semaphore', 'done', serial, TERMINATED)
            return
        # The placeholder also handles a synchronous local completion: never
        # resurrect a finished request when request() returns its cancellation.
        self.incoming[key] = lambda: None

        def ready():
            if key in self.incoming and not link.closed:
                link.send('semaphore', 'ready', serial)

        def done(value):
            if self.incoming.pop(key, None) is not None and not link.closed:
                link.send('semaphore', 'done', serial, value)
        cancel = self.request(port, operation, fields, ready, done)
        if key in self.incoming:
            self.incoming[key] = cancel

    def lost(self, link):
        # Remove a departed task's assertions before releasing its port credits.
        for key in [key for key in self.incoming if key[0] is link]:
            cancel = self.incoming.pop(key, None)
            if cancel is not None: cancel()
        for key in [key for key in self.outgoing if key[0] is link]:
            pending = self.outgoing.pop(key, None)
            if pending is not None: pending[1](TERMINATED)

    def signal(self, pc, event, port, thread, everyone, prepost):
        k = self.kernel
        identity = (k.guest_pid, thread.ident) if thread is not None else None
        state = {'result': None, 'blocked': False}

        def done(value):
            state['result'] = value
            if state['blocked']:
                k.wake(caller, value)
        caller = k.current
        self.request(port, 'signal', (identity, everyone, prepost), lambda: None, done)
        if state['result'] is not None:
            return k.mach_return(pc, event, state['result'])
        state['blocked'] = True
        k.block(pc, dict(on='remote semaphore signal'))

    def wait(self, pc, event, port, signal, deadline, noblock):
        k = self.kernel
        caller = k.current
        state = dict(wait=None, signal=SUCCESS if signal is None else None,
                     started=False, blocked=False, finished=False, cancel_result=None)
        cancel_wait = [None]

        def finish():
            if state['finished'] or state['wait'] is None or state['signal'] is None:
                return
            state['finished'] = True
            if state['blocked']:
                k.wake(caller, state['wait'])

        def signalled(value):
            state['signal'] = value
            if value != SUCCESS and state['wait'] is None:
                state['cancel_result'] = value
                if cancel_wait[0] is not None: cancel_wait[0](value)
            finish()

        def ready():
            if state['started'] or signal is None:
                return
            state['started'] = True
            self.request(signal, 'signal', (None, False, True), lambda: None, signalled)

        def done(value):
            state['wait'] = value
            ready()
            finish()
        cancel_wait[0] = self.request(port, 'wait',
                                     ((k.guest_pid, caller.ident), deadline, noblock), ready, done)
        # Local ready() can synchronously discover a terminated signal object
        # before request() has returned its wait cancellation.
        if state['cancel_result'] is not None and state['wait'] is None:
            cancel_wait[0](state['cancel_result'])
        if state['finished']:
            cancel_wait[0]()
            return k.mach_return(pc, event, state['wait'])
        state['blocked'] = True
        k.block(pc, dict(on='remote semaphore wait'))


def for_kernel(kernel):
    world = kernel.task_world
    manager = getattr(world, 'semaphores', None)
    if manager is None:
        manager = world.semaphores = Semaphores(world)
    return manager
