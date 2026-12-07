"""Close one Xcode window the way AppKit closes it, for a viewer's close box (a native window's X).

A window like What's New has no close control of its own, and a key equivalent does not reach it here. So a 'close-window' input asks real
AppKit, on the main thread, at the entry of -[NSApplication nextEventMatchingMask:untilDate:inMode:dequeue:] or its internal
_nextEventMatchingEventMask: form (the boundaries arm64_window_capture already uses, where no event is being handled):

  window = [NSApp windowWithWindowNumber:N]
  if window is [NSApp modalWindow]: [NSApp stopModal]   (the window that owns the session must not stay disabled behind it)
  if window's style mask has NSWindowStyleMaskClosable (2): [window performClose:nil]   (as its close button: delegate, then close)
  else: [window close]

Every effect, notifications included, is AppKit's own, so the rest of Xcode learns of the close as it would on a Mac. Nothing is patched;
the hook only observes. A window number Xcode does not know is answered by nil, and every call after it is sent to nil (nothing happens).
"""
import json
import os
import struct
import time

OBJC = '/usr/lib/libobjc.A.dylib'
APPKIT = '/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit'
SELECTORS = ('nextEventMatchingMask:untilDate:inMode:dequeue:', '_nextEventMatchingEventMask:untilDate:inMode:dequeue:', 'windowWithWindowNumber:', 'modalWindow', 'stopModal', 'styleMask',
             'performClose:', 'close')
CLOSABLE = 2  # NSWindowStyleMaskClosable


def request(kernel, window):
    """Queue a close for guest window `window` (a WindowServer window number); done at the next safe main-thread boundary."""
    pending = kernel.__dict__.setdefault('window_close_requests', [])
    if window not in pending:
        pending.append(window)


def poll(kernel, log):
    """From the host poll, with the CPU stopped: install the observer once, on the main thread, when a close is waiting."""
    if not kernel.__dict__.get('window_close_requests') or kernel.__dict__.get('window_close_hook') is not None:
        return
    if getattr(getattr(kernel, 'current', None), 'ident', None) != 1 or kernel.__dict__.get('window_close_installing'):
        return
    if getattr(kernel, 'native_capture_running', False) or getattr(kernel, 'native_capture_installing', False):
        return
    bridge = getattr(kernel.read, '__self__', None)
    if bridge is None:
        raise ValueError('Window close has no guest bridge')
    install(kernel, bridge, log)


def install(kernel, bridge, log):
    from arm64_callbacks import Invocation, Sequence
    from unicorn import UC_HOOK_CODE, arm64_const as regs
    uc = kernel.machine
    cache = bridge.cache
    app = struct.unpack('<Q', bridge.read(cache.lookup(APPKIT, '_NSApp'), 8))[0]
    if not app:
        return  # No NSApplication yet: try again at a later poll.
    found = dict(app=app, send=cache.lookup(OBJC, '_objc_msgSend'))
    flags = {register: uc.reg_read(register) for register in (regs.UC_ARM64_REG_NZCV, regs.UC_ARM64_REG_FPCR, regs.UC_ARM64_REG_FPSR)}
    kernel.window_close_installing = True
    bridge.native_capture_needs_runner = True  # arm64_runner.intercept hands the stopped runner over, for defer.

    def save(key):
        found[key] = uc.reg_read(regs.UC_ARM64_REG_X0)

    def selector(name):
        return Invocation(cache.lookup(OBJC, '_sel_registerName'), (bridge.alloc(name.encode() + b'\0'),), 'window-close: sel_registerName ' + name,
                          complete=lambda: save(name))

    def class_args(name):
        def begin():
            uc.reg_write(regs.UC_ARM64_REG_X0, found['class'])
            uc.reg_write(regs.UC_ARM64_REG_X1, found[name])
        return begin

    def installed():
        runner = getattr(bridge, 'native_capture_runner', None)
        address = found.get('implementation')
        internal = found.get('internal_implementation')
        kernel.window_close_installing = False
        bridge.native_capture_needs_runner = False
        for register, value in flags.items():
            uc.reg_write(register, value)
        if not address or runner is None:
            kernel.window_close_hook = False
            log(action='window close unavailable', implementation=hex(address or 0), runner=runner is not None)
            return

        def watching(name):
            def entered(machine, where, size, user):
                if getattr(getattr(kernel, 'current', None), 'ident', None) != 1 or kernel.__dict__.get('window_close_running'):
                    return
                if machine.reg_read(regs.UC_ARM64_REG_X0) != found['app'] or machine.reg_read(regs.UC_ARM64_REG_X1) != found[name]:
                    return
                if kernel.__dict__.get('window_close_resume_entry') == where:
                    kernel.window_close_resume_entry = None
                    return
                if kernel.__dict__.get('window_close_requests') and not kernel.__dict__.get('window_close_deferred'):
                    kernel.window_close_deferred = True
                    runner.defer(lambda: start(kernel, bridge, found, where, log))
            return entered
        # Both event methods, as arm64_window_capture watches them: a modal loop may pull through the internal one only.
        kernel.window_close_hook = [uc.hook_add(UC_HOOK_CODE, watching(SELECTORS[0]), begin=address, end=address)]
        if internal and internal != address:
            kernel.window_close_hook.append(uc.hook_add(UC_HOOK_CODE, watching(SELECTORS[1]), begin=internal, end=internal))
        uc.ctl_flush_tb()  # A hook misses code already translated.
        log(action='window close observer installed', address=hex(address))

    calls = [Invocation(cache.lookup(OBJC, '_object_getClass'), (app,), 'window-close: object_getClass of NSApp', complete=lambda: save('class'))]
    calls += [selector(name) for name in SELECTORS]
    calls.append(Invocation(cache.lookup(OBJC, '_class_getMethodImplementation'), label='window-close: class_getMethodImplementation',
                            begin=class_args(SELECTORS[0]), complete=lambda: save('implementation')))
    calls.append(Invocation(cache.lookup(OBJC, '_class_getMethodImplementation'), label='window-close: class_getMethodImplementation internal',
                            begin=class_args(SELECTORS[1]), complete=lambda: save('internal_implementation')))
    bridge.callbacks.schedule(Sequence(calls, complete=installed), uc.reg_read(regs.UC_ARM64_REG_PC))


def start(kernel, bridge, found, where, log):
    """With the CPU stopped at the event-method entry on the main thread: close the oldest requested window, then resume there."""
    from arm64_callbacks import Invocation, Sequence
    from unicorn import arm64_const as regs
    uc = kernel.machine
    kernel.window_close_deferred = False
    pending = kernel.__dict__.get('window_close_requests') or []
    if not pending:
        return
    number = pending.pop(0)
    state = dict(number=number)
    flags = {register: uc.reg_read(register) for register in (regs.UC_ARM64_REG_NZCV, regs.UC_ARM64_REG_FPCR, regs.UC_ARM64_REG_FPSR)}

    def message(receiver, name, argument=None):
        def begin():
            uc.reg_write(regs.UC_ARM64_REG_X0, receiver())
            uc.reg_write(regs.UC_ARM64_REG_X1, found[name])
            if argument is not None:
                uc.reg_write(regs.UC_ARM64_REG_X2, argument())
        return begin

    def keep(key):
        def complete():
            state[key] = uc.reg_read(regs.UC_ARM64_REG_X0)
        return complete

    window = lambda: state.get('window', 0)
    modal_owner = lambda: found['app'] if state.get('window') and state.get('modal') == state['window'] else 0
    send = found['send']
    calls = [
        Invocation(send, label=f'window-close: windowWithWindowNumber: {number}', begin=message(lambda: found['app'], 'windowWithWindowNumber:', lambda: number), complete=keep('window')),
        Invocation(send, label='window-close: modalWindow', begin=message(lambda: found['app'], 'modalWindow'), complete=keep('modal')),
        Invocation(send, label='window-close: styleMask', begin=message(window, 'styleMask'), complete=keep('mask')),
        Invocation(send, label='window-close: stopModal', begin=message(modal_owner, 'stopModal')),
        Invocation(send, label='window-close: close', begin=lambda: message(window, 'performClose:' if state.get('mask', 0) & CLOSABLE else 'close', lambda: 0)()),
    ]

    def complete():
        kernel.window_close_running = False
        kernel.window_close_resume_entry = where
        for register, value in flags.items():
            uc.reg_write(register, value)
        log(action='window closed by AppKit' if state.get('window') else 'window close: no such AppKit window', window=number,
            ns_window=hex(state.get('window', 0)), modal=bool(state.get('window')) and state.get('modal') == state.get('window'),
            closable=bool(state.get('mask', 0) & CLOSABLE))
    kernel.window_close_running = True
    bridge.callbacks.schedule(Sequence(calls, complete=complete), where)
