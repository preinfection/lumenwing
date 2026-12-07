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
             'performClose:', 'close', 'stringWithUTF8String:', 'fileURLWithPath:', 'sharedDocumentController',
             'openDocumentWithContentsOfURL:display:completionHandler:', 'description', 'makeDocumentWithContentsOfURL:ofType:error:', 'addDocument:',
             'makeWindowControllers', 'showWindows', 'windowNumber', 'className', 'UTF8String', 'title', 'isVisible', '_handleAEReopen:', 'alloc', 'initWithContentsOfURL:ofType:error:',
             'filePathForPathString:', 'retain')
CLASSES = ('NSString', 'NSURL', 'NSDocumentController', 'IDEWorkspaceDocument', 'DVTFilePath')
# Xcode types a file by asking LaunchServices for its URL's content type, and there is no LaunchServices database here (nothing serves
# com.apple.lsd.mapdb), so a workspace never opened. Measured 2026-12-07 with branch probes: -[IDEWorkspaceDocument readFromURL:ofType:error:]
# -> +[IDEContainer _retainedContainerAtFilePath:...] -> +[IDEContainerCore retainedContainerCoreAtFilePath:ofType:nil error:] ->
# -[DVTFilePath fileDataTypeFromFileContent] -> +[DVTFileDataType _launchServicesUTIForFileAtPath:consideringFileContent:YES]
# (DVTFoundation 0xb1784): getResourceValue:forKey: answered NO, the content guess gave a plain folder type, which has no container
# extension, so the container core was nil. Every way through that method reaches LAUNCH_SERVICES_ANSWER with LaunchServices'
# answer in x2 (nil when it had none) and the path (a DVTFilePath, one object per path) in x19. For a path being opened here, a nil
# answer becomes the type Xcode's own Info.plist declares for the extension: what a LaunchServices database built from it would say.
DVT_FOUNDATION = 'DVTFoundation.framework/Versions/A/DVTFoundation'
LAUNCH_SERVICES_ANSWER = 0xb199c  # bl _convertFromLaunchServicesDynamicUTIIfNeeded:, after mov x0, x22; mov x2, x21
LAUNCH_SERVICES_ANSWER_CODE = bytes.fromhex('e00316aa' 'e20315aa' '193b0c94')  # the 12 bytes from LAUNCH_SERVICES_ANSWER - 8
# A declared type's document class, made directly: with no LaunchServices database the type is not a known UTType, so the document
# controller's own makeDocumentWithContentsOfURL:ofType:error: answered nil with no error for a workspace (measured 2026-12-07).
DOCUMENT_CLASSES = {'com.apple.dt.document.workspace': 'IDEWorkspaceDocument'}
# The document-open completion block's code: a libobjc function that is a bare `ret` and that nothing calls (garbage collection is gone),
# so a hook there sees exactly the block's calls: (block, document, wasAlreadyOpen, error).
OPEN_DONE = '_objc_start_collector_thread'
CLOSABLE = 2  # NSWindowStyleMaskClosable


def request(kernel, window):
    """Queue a close for guest window `window` (a WindowServer window number); done at the next safe main-thread boundary."""
    pending = kernel.__dict__.setdefault('window_close_requests', [])
    if window not in pending:
        pending.append(window)


def request_open(kernel, path):
    """Queue opening the document at guest path `path` through Xcode's own document controller, as its Open... or a double-click would end:
    [[NSDocumentController sharedDocumentController] openDocumentWithContentsOfURL:[NSURL fileURLWithPath:path] display:YES completionHandler:nil].
    (A Mac hands a double-clicked file to the app as an 'odoc' Apple Event, which this kernel does not deliver; AppKit does not read files from argv.)"""
    kernel.__dict__.setdefault('window_close_requests', []).append(('open', path))


def request_reopen(kernel):
    """Queue what a click on the app's Dock icon does: AppKit's reopen handler, -[NSApplication _handleAEReopen:] (no modal window, then
    the delegate's applicationShouldHandleReopen:hasVisibleWindows:, then -_doOpenUntitled), with no Apple event (it reads the event only
    for a display hint). There is no Dock here, and Xcode shows no window again by itself (Cancel in Open... left none, 2026-12-07)."""
    kernel.__dict__.setdefault('window_close_requests', []).append(('reopen',))


def request_inspect(kernel, window=0):
    """Queue a log line naming AppKit's modal window (window 0) or window `window`: number, class, title, visible."""
    kernel.__dict__.setdefault('window_close_requests', []).append(('inspect', window))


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
        done = cache.lookup(OBJC, OPEN_DONE)
        if done and bytes(bridge.read(done, 4)) == bytes.fromhex('c0035fd6'):
            kernel.document_open_done = done

            def opened(machine, where, size, user):
                if machine.reg_read(regs.UC_ARM64_REG_X0) != kernel.__dict__.get('document_handler'):
                    return
                if kernel.__dict__.get('document_describe_resume') == where:
                    kernel.document_describe_resume = None
                    return
                document, error = machine.reg_read(regs.UC_ARM64_REG_X1), machine.reg_read(regs.UC_ARM64_REG_X3)
                log(action='document open finished', document=hex(document), already_open=bool(machine.reg_read(regs.UC_ARM64_REG_X2) & 0xff),
                    error=hex(error))
                if error:
                    runner.defer(lambda: describe(kernel, bridge, found, where, error, log))
            kernel.window_close_hook.append(uc.hook_add(UC_HOOK_CODE, opened, begin=done, end=done))
        uc.ctl_flush_tb()  # A hook misses code already translated.
        log(action='window close observer installed', address=hex(address))

    calls = [Invocation(cache.lookup(OBJC, '_object_getClass'), (app,), 'window-close: object_getClass of NSApp', complete=lambda: save('class'))]
    calls += [selector(name) for name in SELECTORS]
    calls += [Invocation(cache.lookup(OBJC, '_objc_getClass'), (bridge.alloc(name.encode() + b'\0'),), 'window-close: objc_getClass ' + name,
                         complete=lambda name=name: save('class:' + name)) for name in CLASSES]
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
    cache = bridge.cache
    kernel.window_close_deferred = False
    pending = kernel.__dict__.get('window_close_requests') or []
    if not pending:
        return
    number = pending.pop(0)
    state = dict(number=number)
    opening = isinstance(number, tuple)
    flags = {register: uc.reg_read(register) for register in (regs.UC_ARM64_REG_NZCV, regs.UC_ARM64_REG_FPCR, regs.UC_ARM64_REG_FPSR)}

    def message(receiver, name, *arguments):
        def begin():
            uc.reg_write(regs.UC_ARM64_REG_X0, receiver())
            uc.reg_write(regs.UC_ARM64_REG_X1, found[name])
            for register, argument in zip((regs.UC_ARM64_REG_X2, regs.UC_ARM64_REG_X3, regs.UC_ARM64_REG_X4), arguments):
                uc.reg_write(register, argument())
        return begin

    def keep(key):
        def complete():
            state[key] = uc.reg_read(regs.UC_ARM64_REG_X0)
        return complete

    window = lambda: state.get('window', 0)
    modal_owner = lambda: found['app'] if state.get('window') and state.get('modal') == state['window'] else 0
    send = found['send']
    inspecting = opening and number[0] == 'inspect'
    typed = opening and number[0] == 'open-typed'
    reopening = opening and number[0] == 'reopen'
    if reopening:
        calls = [Invocation(send, label='reopen: _handleAEReopen:', begin=message(lambda: found['app'], '_handleAEReopen:', lambda: 0))]
    elif typed:
        # No LaunchServices database here, so AppKit cannot type a URL and openDocument... fails with Cocoa error 256 "couldn't be
        # opened" (measured 2026-12-07, for the .xcodeproj and its folder alike). With the type Xcode's Info.plist declares for the
        # extension, make the document and show it as openDocument... would. (A bare .xcodeproj as com.apple.xcode.project,
        # Xcode3ProjectDocument, answered DVTFoundation -1 "Could not open"; capture-profiled-source.py opens a .xcworkspace.)
        path = bridge.alloc(number[1].encode() + b'\0')
        declared = number[2] if len(number) > 2 and number[2] else (
            'com.apple.dt.document.workspace' if number[1].rstrip('/').endswith('.xcworkspace') else 'com.apple.xcode.project')
        kind = bridge.alloc(declared.encode() + b'\0')
        error_slot = bridge.alloc(bytes(8))
        document = lambda: state.get('document', 0)
        calls = [
            Invocation(send, label='open-typed: modalWindow', begin=message(lambda: found['app'], 'modalWindow'), complete=keep('modal')),
            Invocation(send, label='open-typed: path', begin=message(lambda: 0 if state.get('modal') else found['class:NSString'], 'stringWithUTF8String:', lambda: path),
                       complete=keep('string')),
            Invocation(send, label='open-typed: type', begin=message(lambda: found['class:NSString'] if state.get('string') else 0, 'stringWithUTF8String:', lambda: kind),
                       complete=keep('kind')),
            Invocation(send, label='open-typed: url', begin=message(lambda: found['class:NSURL'] if state.get('string') else 0, 'fileURLWithPath:', lambda: state['string']),
                       complete=keep('url')),
            Invocation(send, label='open-typed: controller', begin=message(lambda: found['class:NSDocumentController'], 'sharedDocumentController'), complete=keep('controller')),
        ] + declared_type_calls(kernel, bridge, found, message, keep, state, log) + ([
            Invocation(send, label='open-typed: alloc ' + DOCUMENT_CLASSES[declared],
                       begin=message(lambda: found['class:' + DOCUMENT_CLASSES[declared]] if state.get('url') else 0, 'alloc'), complete=keep('allocated')),
            Invocation(send, label='open-typed: initWithContentsOfURL:ofType:error:',
                       begin=message(lambda: state.get('allocated', 0), 'initWithContentsOfURL:ofType:error:',
                                     lambda: state['url'], lambda: state['kind'], lambda: error_slot), complete=keep('document')),
        ] if found.get('class:' + DOCUMENT_CLASSES.get(declared, '')) else [
            Invocation(send, label='open-typed: makeDocumentWithContentsOfURL:ofType:error:',
                       begin=message(lambda: state['controller'] if state.get('url') else 0, 'makeDocumentWithContentsOfURL:ofType:error:',
                                     lambda: state['url'], lambda: state['kind'], lambda: error_slot), complete=keep('document')),
        ]) + [
            Invocation(send, label='open-typed: addDocument:', begin=message(lambda: state['controller'] if document() else 0, 'addDocument:', document)),
            Invocation(send, label='open-typed: makeWindowControllers', begin=message(document, 'makeWindowControllers')),
            Invocation(send, label='open-typed: showWindows', begin=message(document, 'showWindows')),
            Invocation(send, label='open-typed: className', begin=message(document, 'className'), complete=keep('class_string')),
            Invocation(send, label='open-typed: class UTF8String', begin=message(lambda: state.get('class_string', 0), 'UTF8String'), complete=keep('class_c')),
            Invocation(send, label='open-typed: error description',
                       begin=message(lambda: 0 if document() or not state.get('url') else struct.unpack('<Q', bytes(bridge.read(error_slot, 8)))[0], 'description'),
                       complete=keep('error_string')),
            Invocation(send, label='open-typed: error UTF8String', begin=message(lambda: state.get('error_string', 0), 'UTF8String'), complete=keep('error_c')),
        ]
    elif inspecting:
        modal = lambda: state.get('modal', 0)
        asked = number[1] if len(number) > 1 else 0
        calls = [Invocation(send, label='inspect: window', begin=message(lambda: found['app'], 'windowWithWindowNumber:' if asked else 'modalWindow', lambda: asked),
                            complete=keep('modal')),
                 Invocation(send, label='inspect: windowNumber', begin=message(modal, 'windowNumber'), complete=keep('number')),
                 Invocation(send, label='inspect: isVisible', begin=message(modal, 'isVisible'), complete=keep('visible')),
                 Invocation(send, label='inspect: className', begin=message(modal, 'className'), complete=keep('class_string')),
                 Invocation(send, label='inspect: class UTF8String', begin=message(lambda: state.get('class_string', 0), 'UTF8String'), complete=keep('class_c')),
                 Invocation(send, label='inspect: title', begin=message(modal, 'title'), complete=keep('title_string')),
                 Invocation(send, label='inspect: title UTF8String', begin=message(lambda: state.get('title_string', 0), 'UTF8String'), complete=keep('title_c'))]
    elif opening and number[0] == 'open':
        kernel.document_last_open = number[1]
        path = bridge.alloc(number[1].encode() + b'\0')
        # A completion handler that does nothing: Xcode's document controller calls the one it is given without a nil check (a nil
        # handler stopped the run with an unmapped read, measured 2026-12-07). A global block: isa, flags BLOCK_IS_GLOBAL, invoke, descriptor.
        descriptor = bridge.alloc(struct.pack('<QQ', 0, 32))
        handler = bridge.alloc(struct.pack('<QIIQQ', cache.lookup('/usr/lib/system/libsystem_blocks.dylib', '__NSConcreteGlobalBlock'), 1 << 28, 0,
                                           kernel.__dict__.get('document_open_done') or cache.lookup(OBJC, '_objc_unretainedPointer'), descriptor))
        kernel.document_handler = handler  # its calls are logged, with the error's description (describe below)
        # Only with no modal window: AppKit drops a document opened during a modal session (the first-launch pages, measured 2026-12-07).
        free = lambda receiver: (lambda: 0 if state.get('modal') else receiver())
        calls = [
            Invocation(send, label='open: modalWindow', begin=message(lambda: found['app'], 'modalWindow'), complete=keep('modal')),
            Invocation(send, label='open: stringWithUTF8String:', begin=message(free(lambda: found['class:NSString']), 'stringWithUTF8String:', lambda: path), complete=keep('string')),
            Invocation(send, label='open: fileURLWithPath:', begin=message(free(lambda: found['class:NSURL']), 'fileURLWithPath:', lambda: state['string']), complete=keep('url')),
            Invocation(send, label='open: sharedDocumentController', begin=message(lambda: found['class:NSDocumentController'], 'sharedDocumentController'), complete=keep('controller')),
            # Only the asynchronous form: IDEDocumentController's synchronous openDocumentWithContentsOfURL:display:error: is an
            # "unreachable" assertion that aborts Xcode (IDEDocumentController.m:2848, measured 2026-12-07).
            Invocation(send, label='open: openDocumentWithContentsOfURL:display:completionHandler:',
                       begin=message(lambda: state['controller'] if state.get('url') else 0, 'openDocumentWithContentsOfURL:display:completionHandler:',
                                     lambda: state['url'], lambda: 1, lambda: handler)),
        ]
    else:calls = [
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
        def text(key):
            address = state.get(key, 0)
            return bytes(bridge.read(address, 200)).split(b'\0')[0].decode('utf-8', 'replace') if address else None
        if reopening:
            log(action='app reopened (as a Dock click)')
            return
        if typed and state.get('modal'):
            kernel.document_open_retry_typed = (number, time.time() + 5)  # again once the modal session is over (arm64_window_input)
            return
        if typed:
            log(action='typed document open', path=number[1], type=declared, allocated=hex(state.get('allocated', 0)), document=hex(state.get('document', 0)), cls=text('class_c'), error=text('error_c'))
            return
        if inspecting:
            log(action='window inspected' if number[1:] and number[1] else 'modal window', asked=number[1] if number[1:] else 0, ns_window=hex(state.get('modal', 0)), window=state.get('number'), visible=bool(state.get('visible', 0) & 0xff),
                cls=text('class_c'), title=text('title_c'))
            return
        if opening and state.get('modal'):
            kernel.document_open_retry = (number[1], time.time() + 5)  # arm64_window_input asks again once the modal session is over.
            log(action='document open waits: a modal window is up', path=number[1], modal=hex(state['modal']))
            return
        if opening:
            log(action='document open asked of AppKit', path=number[1], url=hex(state.get('url', 0)), controller=hex(state.get('controller', 0)))
            return
        log(action='window closed by AppKit' if state.get('window') else 'window close: no such AppKit window', window=number,
            ns_window=hex(state.get('window', 0)), modal=bool(state.get('window')) and state.get('modal') == state.get('window'),
            closable=bool(state.get('mask', 0) & CLOSABLE))
    if opening and not inspecting and not reopening:
        trace_failures(kernel, bridge, log, seconds=20)
    kernel.window_close_running = True
    bridge.callbacks.schedule(Sequence(calls, complete=complete), where)


def declared_type_calls(kernel, bridge, found, message, keep, state, log):
    """Calls that make LaunchServices' missing answer for the path being opened (state['string']) the declared type state['kind'] (see
    LAUNCH_SERVICES_ANSWER). Nothing, with a log line, if this Xcode's DVTFoundation is not the build that was read."""
    from arm64_callbacks import Invocation
    from unicorn import UC_HOOK_CODE, arm64_const as regs
    loader = getattr(bridge, 'loader', None)
    image = next((i for i in getattr(loader, 'images', ()) if str(getattr(i, 'path', '')).endswith(DVT_FOUNDATION)), None)
    if image is None or not found.get('class:DVTFilePath'):
        log(action='declared type unavailable', image=image is not None)
        return []
    at = LAUNCH_SERVICES_ANSWER + image.slide
    if bytes(bridge.read(at - 8, len(LAUNCH_SERVICES_ANSWER_CODE))) != LAUNCH_SERVICES_ANSWER_CODE:
        log(action='declared type unavailable', reason='DVTFoundation differs from the build read', at=hex(at))
        return []
    answers = kernel.__dict__.setdefault('launch_services_answers', {})
    uc = kernel.machine

    def answer(machine, address, size, user):
        declared = answers.get(machine.reg_read(regs.UC_ARM64_REG_X19))
        if declared and not machine.reg_read(regs.UC_ARM64_REG_X2):
            machine.reg_write(regs.UC_ARM64_REG_X2, declared)

    def record():
        if state.get('file_path') and state.get('kind'):
            answers[state['file_path']] = state['kind']  # kept alive by the retains below: the path and type live on in Xcode
            if kernel.__dict__.get('launch_services_answer_hook') is None:
                kernel.launch_services_answer_hook = uc.hook_add(UC_HOOK_CODE, answer, begin=at, end=at)
                uc.ctl_flush_tb()  # A hook misses code already translated.
            log(action='declared type recorded', path=hex(state['file_path']), type=hex(state['kind']))
    send = found['send']
    return [
        Invocation(send, label='declared-type: filePathForPathString:', begin=message(lambda: found['class:DVTFilePath'] if state.get('string') else 0,
                                                                                     'filePathForPathString:', lambda: state['string']), complete=keep('file_path')),
        Invocation(send, label='declared-type: retain path', begin=message(lambda: state.get('file_path', 0), 'retain')),
        Invocation(send, label='declared-type: retain type', begin=message(lambda: state.get('kind', 0), 'retain'), complete=record),
    ]


def trace_failures(kernel, bridge, log, seconds):
    """For `seconds` from now, log every BSD syscall that fails, with its number, errno and any path argument: a document open
    that ends in Cocoa error 256 says nothing of which call failed (measured 2026-12-07). Read only; the syscall's result is unchanged."""
    from unicorn import arm64_const as regs
    kernel.failure_trace_until = time.time() + seconds
    if kernel.__dict__.get('failure_trace_installed'):
        return
    kernel.failure_trace_installed = True
    finish = kernel.bsd_finish
    seen = []

    def text(address):
        try:
            data = bytes(bridge.read(address, 256)).split(b'\0')[0]
        except Exception:
            return None
        return data.decode() if data and data.isascii() and data.startswith(b'/') else None

    def traced(pc, value, failed=False):
        if failed and time.time() < kernel.failure_trace_until and len(seen) < 400:
            uc = kernel.machine
            arguments = [uc.reg_read(register) for register in (regs.UC_ARM64_REG_X0, regs.UC_ARM64_REG_X1, regs.UC_ARM64_REG_X2)]
            entry = dict(number=uc.reg_read(regs.UC_ARM64_REG_X16) & 0xffff, errno=value,
                         paths=[path for path in map(text, arguments) if path], thread=getattr(getattr(kernel, 'current', None), 'ident', None))
            seen.append(entry)
            log(action='syscall failed during document open', **entry)
        return finish(pc, value, failed)
    kernel.bsd_finish = traced


def describe(kernel, bridge, found, where, error, log):
    """Stopped at the document-open completion block on the main thread: log [error description], then resume the block there."""
    from arm64_callbacks import Invocation, Sequence
    from unicorn import arm64_const as regs
    uc = kernel.machine
    flags = {register: uc.reg_read(register) for register in (regs.UC_ARM64_REG_NZCV, regs.UC_ARM64_REG_FPCR, regs.UC_ARM64_REG_FPSR)}
    state = {}

    def call(receiver, name, key):
        def begin():
            uc.reg_write(regs.UC_ARM64_REG_X0, receiver())
            uc.reg_write(regs.UC_ARM64_REG_X1, found[name])
        def complete():
            state[key] = uc.reg_read(regs.UC_ARM64_REG_X0)
        return Invocation(found['send'], label='document-open: ' + name, begin=begin, complete=complete)

    def complete():
        for register, value in flags.items():
            uc.reg_write(register, value)
        kernel.document_describe_resume = where
        text = bytes(bridge.read(state['c'], 2000)).split(b'\0')[0].decode('utf-8', 'replace') if state.get('c') else None
        log(action='document open error', error=hex(error), description=text)
        if kernel.__dict__.get('document_last_open') and 'Code=256' in (text or ''):
            # No type for the URL (no LaunchServices database): open it again with Xcode's declared project type (start, 'open-typed').
            kernel.__dict__.setdefault('window_close_requests', []).append(('open-typed', kernel.document_last_open))
            kernel.document_last_open = None
    bridge.callbacks.schedule(Sequence([call(lambda: error, 'description', 'string'), call(lambda: state.get('string', 0), 'UTF8String', 'c')],
                                       complete=complete), where)
