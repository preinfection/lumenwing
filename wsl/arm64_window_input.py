"""Real clicks and keys from the viewer: opt-in with LUMENWING_INPUT_DIR. The viewer writes one JSON file for each mouse button or key change the user makes.

This only turns what a person did in the viewer into WindowServer's real event datagrams (post_mouse_event). Nothing here invents input.
"""
import json
import os
import pathlib
import time
from arm64_keyboard import KEY_TYPES, MAC_KEYCODES, translate_key
from arm64_source_identity import source_token
from arm64_window_input_fast import is_inotify_available, poll_input_fast

MOUSE_TYPES = {'left-down': 1, 'left-up': 2, 'right-down': 3, 'right-up': 4, 'mouse-moved': 5, 'left-dragged': 6}
DISPLAY_WINDOW = 0x7fffffff  # input from a whole-display compositor (arm64_ca_companion --context 0): hit-tested by route_display_input
# A real Mac queues events while an app is busy. Here the guest polls only when it reaches the kernel, so a busy main thread or a stop can take minutes: at 10 s, real clicks on r72 were lost (19:10, 19:14). An old run's clicks are still refused by token and epoch.
STALE_SECONDS = 300
LOG_NAME = 'input-log.jsonl'  # Not *.json, so the mailbox never reads it as input.


def route_display_input(server, click):
    """Input from a whole-display compositor (window DISPLAY_WINDOW, display coordinates, top-left origin) to the window under it, in that window's
    coordinates, as a WindowServer hit-tests: the topmost window in its published layout (level, then stacking) whose frame holds the
    point. A press keeps its window until release (drags and menu tracking); keys go to the topmost window. No window there: left as DISPLAY_WINDOW and dropped as no such window."""
    import json as _json
    layout = _json.loads(server.__dict__.get('_layout_text') or '{"windows":[]}')['windows']
    grab = server.__dict__.get('_display_grab')
    x, y = click.get('x', 0), click.get('y', 0)
    target = None
    if click['event'] in KEY_TYPES:
        target = layout[-1] if layout else None
    elif grab is not None and click['event'] in ('left-dragged', 'left-up', 'right-up'):
        target = next((row for row in layout if row['window'] == grab), None)
    if target is None and click['event'] not in KEY_TYPES:
        target = next((row for row in reversed(layout) if row['x'] <= x < row['x'] + row['width'] and row['y'] <= y < row['y'] + row['height']), None)
    if target is None:
        return
    if click['event'] in ('left-down', 'right-down'):
        server._display_grab = target['window']
    elif click['event'] in ('left-up', 'right-up'):
        server._display_grab = None
    click['window'] = target['window']
    if click['event'] not in KEY_TYPES:
        click['x'], click['y'] = x - target['x'], y - target['y']


def log_input(kernel, folder, **fields):
    """Record what happened to one viewer input, in the trace and in a file readable while the run stays alive. A trace is only written when a run ends."""
    now = time.time()
    queued_at = fields.get('queued_at')
    if queued_at is not None and 'latency_ms' not in fields:
        fields['latency_ms'] = round(max(0.0, (now - queued_at) * 1000.0), 3)
    entry = dict(kind='input', **fields)
    kernel.record(entry)
    with open(os.path.join(folder, LOG_NAME), 'a') as log:
        log.write(json.dumps(dict(entry, at=now)) + '\n')


TRACED_METHODS = ('-[NSApplication(NSEventRouting) sendEvent:]', '-[NSWindow(NSEventRouting) sendEvent:]', '-[NSWindow(NSEventRouting) _reallySendEvent:isDelayedEvent:]', '-[NSWindow screen]',
                  '-[NSScrollView scrollWheel:]', '-[NSClipView scrollToPoint:]', '-[NSClipView _immediateScrollToPoint:]',
                  '-[NSClipView setBoundsOrigin:]', '-[NSScrollView reflectScrolledClipView:]', '-[NSResponder scrollWheel:]',
                  '-[NSClipView _animatedScrollToPoint:]', '-[NSScrollAnimationHelper scrollToPoint:]',
                  '-[NSScrollAnimationHelper setCurrentProgress:]', '-[NSScrollAnimationHelper _displayLinkProvider]',
                  '-[NSScrollingBehaviorLegacy scrollView:scrollWheelWithEvent:]',
                  '-[NSScrollingBehaviorConcurrentVBL scrollView:scrollWheelWithEvent:]',
                  '-[NSScrollingBehaviorSingleThreadedVBL scrollView:scrollWheelWithEvent:]',
                  '-[NSScrollingBehaviorSingleThreadedVBL _advanceTimeWithDisplayLink:]',
                  '-[NSScrollingBehaviorSingleThreadedVBL scrollingAnimatorTrackingMayBegin:]',
                  '-[NSScrollingBehaviorSingleThreadedVBL scrollingAnimatorTrackingBegan:]',
                  '-[NSScrollingBehaviorSingleThreadedVBL scrollingAnimatorTrackingEnded:]',
                  '-[NSScreen(NSDisplayLink) displayLinkWithTarget:selector:]',
                  '-[NSScreen(NSDisplayLinkInternal) _displayLinkWithOptions:target:selector:]',
                  '-[CADisplayLink addToRunLoop:forMode:]', '-[CADisplayLink setPaused:]',
                  '__ZN2CA7Display11DisplayLink19update_timer_lockedEb',
                  '__ZN2CA7Display11DisplayLink18start_timer_lockedEv',
                  '__ZN2CA7Display11DisplayLink14dispatch_itemsEyyy',
                  '-[_NSScrollingClipViewAnimation _advanceWithDisplayLink:]',
                  '-[NSScroller hitTest:]', '-[NSScroller testPart:]', '-[NSScroller mouseDown:]', '-[NSScroller trackKnob:]', '-[NSScroller trackPagingArea:]',
                  '-[NSScrollerImp setExpanded:]', '-[NSScrollerImp mouseEnteredScroller]', '-[NSResponder mouseDown:]', '-[NSView mouseDown:]', '-[NSTextView mouseDown:]',
                  # clicks on controls and in other windows (display compositor, 2026-12-06)
                  '-[NSControl mouseDown:]', '-[NSButton mouseDown:]', '-[NSCell trackMouse:inRect:ofView:untilMouseUp:]',
                  '-[NSWindow makeKeyWindow]', '-[NSWindow becomeKeyWindow]', '-[NSApplication(NSEventRouting) _handleMouseDown:]',
                  '-[NSWindow(NSEventRouting) _handleMouseDownEvent:isDelayedEvent:]', '-[NSWindow acceptsMouseMovedEvents]',
                  '-[NSApplication(NSEventRouting) nextEventMatchingMask:untilDate:inMode:dequeue:]',
                  '-[NSApplication _obtainKeyFocus]', '-[NSApplication _setHasKeyFocus:]', '-[NSApplication _hasKeyFocus]',
                  '-[NSApplication _handleKeyFocusNotification:withEvent:]', '-[NSApplication _stealKeyFocusWithOptions:]',
                  '-[NSApplication _setKeyWindow:]', '-[_NSGestureEnvironmentBase hasDelayedEvents]',
                  '-[NSGestureRecognizer _enqueueDelayedEventsToSend]', '+[NSEvent _delayedEventMatchingMask:pull:]',
                  '____NSGestureRecognizerSortAndSendDelayedEvents_block_invoke')
TRACE_LIMIT = 2000


def poll_input_trace(kernel, folder):
    """Opt-in: touch <mailbox>/trace-on to log entry to a few real AppKit event methods, showing where a click went. Observes only: nothing is patched and no guest state
    changes. It waits for the file because the symbol scan takes seconds, long enough to make queued input stale, so it must finish before a click is sent. A failure here is
    reported in the log and never ends the run. It forgets translated code once, because a hook misses a block already translated."""
    if getattr(kernel, 'input_trace_installed', False) or not os.path.exists(os.path.join(folder, 'trace-on')):
        return
    kernel.input_trace_installed = True
    try:
        install_input_trace(kernel, folder)
    except Exception as problem:
        log_input(kernel, folder, action='input trace failed', error=repr(problem))


def install_input_trace(kernel, folder):
    from unicorn import UC_HOOK_CODE
    import arm64_progress
    loader = getattr(getattr(kernel.read, '__self__', None), 'loader', None)
    images = [image for image in getattr(loader, 'images', ()) if str(image.path).rsplit('/',1)[-1] in ('AppKit','QuartzCore')]
    if not images:
        log_input(kernel, folder, action='input trace not installed: AppKit is not loaded')
        return
    wanted = set(TRACED_METHODS)
    found = {}
    for image in images:
        table = arm64_progress.Table(image)
        for address, strx in zip(table.addresses, table.strings):
            text = table.text(strx)
            if text in wanted:
                found[text] = address
    count = [0]

    def watching(name):
        def hit(uc, address, size, user):
            if count[0] < TRACE_LIMIT:
                count[0] += 1
                try:
                    entry = dict(kind='input-trace', method=name, at=time.time())
                    if name in ('-[NSClipView scrollToPoint:]', '-[NSClipView _immediateScrollToPoint:]', '-[NSClipView setBoundsOrigin:]'):
                        try:
                            import struct
                            from unicorn.arm64_const import UC_ARM64_REG_D0, UC_ARM64_REG_D1, UC_ARM64_REG_X0, UC_ARM64_REG_X2, UC_ARM64_REG_X3
                            entry.update(receiver=uc.reg_read(UC_ARM64_REG_X0),
                                         point_fpr=[struct.unpack('<d', struct.pack('<Q', uc.reg_read(reg)))[0] for reg in (UC_ARM64_REG_D0, UC_ARM64_REG_D1)],
                                         point_gpr=[uc.reg_read(UC_ARM64_REG_X2), uc.reg_read(UC_ARM64_REG_X3)])
                        except Exception as problem:
                            entry['register_error'] = repr(problem)
                    with open(os.path.join(folder, LOG_NAME), 'a') as log:
                        log.write(json.dumps(entry) + '\n')
                except OSError:
                    pass  # A full disk must not disturb the guest.
        return hit
    kernel.input_trace_hooks = [kernel.machine.hook_add(UC_HOOK_CODE, watching(name), begin=address, end=address) for name, address in found.items()]
    if found.get('-[NSWindow screen]')==0x18a4daea0:
        from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_X19,UC_ARM64_REG_X20,UC_ARM64_REG_X21
        observed={}
        def screen_check(label,screen_register,owner_register):
            def hit(uc,address,size,user):
                pair=(uc.reg_read(owner_register),uc.reg_read(screen_register))
                if observed.get(label)==pair:return
                observed[label]=pair
                with open(os.path.join(folder,LOG_NAME),'a') as log:
                    log.write(json.dumps(dict(kind='scroll-screen-check',site=label,owner=pair[0],screen=pair[1],at=time.time()))+'\n')
            return hit
        kernel.input_trace_hooks.append(kernel.machine.hook_add(UC_HOOK_CODE,screen_check('NSWindow screen result',UC_ARM64_REG_X0,UC_ARM64_REG_X19),begin=0x18a4daed0,end=0x18a4daed0))
        if found.get('-[NSScrollingBehaviorSingleThreadedVBL scrollingAnimatorTrackingBegan:]')==0x18af2adb0:
            kernel.input_trace_hooks.append(kernel.machine.hook_add(UC_HOOK_CODE,screen_check('scroll display-link screen gate',UC_ARM64_REG_X21,UC_ARM64_REG_X20),begin=0x18af2ae1c,end=0x18af2ae1c))
            kernel.input_trace_hooks.append(kernel.machine.hook_add(UC_HOOK_CODE,screen_check('scroll created display link',UC_ARM64_REG_X0,UC_ARM64_REG_X20),begin=0x18af2af08,end=0x18af2af08))
        if found.get('__ZN2CA7Display11DisplayLink19update_timer_lockedEb')==0x18ddd7c28:
            from unicorn.arm64_const import UC_ARM64_REG_Q8
            def timer_period(uc,address,size,user):
                import struct
                pair=(uc.reg_read(UC_ARM64_REG_X19),uc.reg_read(UC_ARM64_REG_Q8)&((1<<64)-1))
                if observed.get('timer period')==pair:return
                observed['timer period']=pair
                with open(os.path.join(folder,LOG_NAME),'a') as log:
                    log.write(json.dumps(dict(kind='scroll-display-link-period',owner=pair[0],period=struct.unpack('<d',struct.pack('<Q',pair[1]))[0],at=time.time()))+'\n')
            kernel.input_trace_hooks.append(kernel.machine.hook_add(UC_HOOK_CODE,timer_period,begin=0x18ddd7ca0,end=0x18ddd7ca0))
    kernel.machine.ctl_flush_tb()
    log_input(kernel, folder, action='input trace installed', methods=sorted(found), missing=sorted(wanted - set(found)))


def dump_threads(kernel, folder):
    """Read only: on a threads-dump-request file beside the input folder, write every guest thread's state and stack to threads-dump.json. The run is otherwise untouched, and a failure here is written down and never stops it."""
    request = pathlib.Path(folder).parent / 'threads-dump-request'
    if not request.exists():
        return
    request.unlink()
    import json as _json, struct
    from unicorn import UcError
    from unicorn.arm64_const import UC_ARM64_REG_FP, UC_ARM64_REG_PC, UC_ARM64_REG_SP
    from arm64_threads import CONTEXT
    machine = kernel.machine
    out = []
    try:
        import arm64_progress
        bridge = getattr(kernel, 'bridge', None) or getattr(getattr(kernel, 'read', None), '__self__', None)
        loader = getattr(bridge, 'loader', None) or getattr(kernel, 'loader', None)
        if loader is None:  # The kernel holds no link to it; found once, only for names.
            import gc, arm64_dyld
            loader = next((item for item in gc.get_objects() if isinstance(item, arm64_dyld.Loader)), None)
        try:
            symbols = getattr(kernel, 'thread_dump_symbols', None)
            if loader is None:
                symbols = None
            elif symbols is None or symbols.loader is not loader:
                symbols = kernel.thread_dump_symbols = arm64_progress.Symbols(loader)
            if symbols is not None:
                images = tuple(id(image) for image in loader.images)
                if getattr(kernel, 'thread_dump_images', None) != images:
                    symbols.count = -1
                    symbols.names.clear()
                    symbols.tables = {key: table for key, table in symbols.tables.items() if key in images}
                    kernel.thread_dump_images = images
        except Exception: symbols = None  # names are a convenience; the threads are what the dump is for
        def name(address, lookup=symbols.name if symbols is not None else None):
            # A frame that cannot be named is still a frame: measured 2026-11-30 in a child task, a lookup raised "operation forbidden on
            # released memoryview object" and lost the whole dump.
            try: return lookup(address) if lookup else dict(address=hex(address))
            except Exception: return dict(address=hex(address))
        for thread in kernel.threads.values():
            if thread.state == 'exited':
                continue
            if thread.context is not None:
                fp, pc = thread.context[CONTEXT.index(UC_ARM64_REG_FP)], thread.context[CONTEXT.index(UC_ARM64_REG_PC)]
            else:
                fp, pc = machine.reg_read(UC_ARM64_REG_FP), machine.reg_read(UC_ARM64_REG_PC)
            frames = [name(pc & ((1 << 48) - 1))]
            while len(frames) < 60 and fp and not fp & 15:
                try:
                    parent, link = struct.unpack('<QQ', bytes(machine.mem_read(fp, 16)))
                except UcError:
                    break
                if link:
                    frames.append(name(link & ((1 << 40) - 1)))
                if parent <= fp or parent - fp > 8 * 1024 * 1024:
                    break
                fp = parent
            out.append(dict(thread.describe(), frames=frames))
        target = pathlib.Path(folder).parent / 'threads-dump.json'
        temporary = target.with_suffix('.tmp')
        temporary.write_text(_json.dumps(out, default=str))
        temporary.replace(target)
        server = getattr(getattr(kernel, 'launchd', None), 'windowserver', None)
        windows = {ident: {key: (value if isinstance(value, (int, float, str, bool, type(None), tuple, list)) else (dict(value) if isinstance(value, dict) else repr(value)[:200])) for key, value in window.items() if not isinstance(value, (bytes, bytearray, memoryview))} for ident, window in (server.windows.items() if server is not None else ())}
        (pathlib.Path(folder).parent / 'windows-dump.json').write_text(_json.dumps(windows, default=lambda value: repr(value)[:200]))
    except Exception as problem:
        target = pathlib.Path(folder).parent / 'threads-dump.json'
        temporary = target.with_suffix('.tmp')
        temporary.write_text(_json.dumps(dict(error=repr(problem), partial=out), default=str))
        temporary.replace(target)


def _handle_requests_fast(kernel, folder, watcher):
    flags = watcher.request_flags
    if 'threads-dump-request' in flags:
        dump_threads(kernel, folder)
    if 'trace-on' in flags and not getattr(kernel, 'input_trace_installed', False):
        poll_input_trace(kernel, folder)
    if getattr(kernel, 'guest_watch', None) is not None or 'watch-on' in flags:
        import arm64_guest_watch
        arm64_guest_watch.poll(kernel, folder)


def _unique_fields(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError('duplicate input field')
    return record


def _read_record(path):
    # Bound the existing read, including escaped UTF-16 and JSON framing.
    # A bad record must not strand later names already taken by inotify.
    with path.open('rb') as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        return None
    try:
        item = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return None
    if type(item) is dict and type(item.get('event')) is str:
        return item
    return None


def _valid_key_envelope(item):
    window = item.get('window')
    at = item.get('at')
    return (type(window) is int and 0 <= window <= 0xffffffff
            and type(at) in (float, int) and 0 <= at <= time.time() + STALE_SECONDS
            and ('source_epoch' not in item or type(item['source_epoch']) is int)
            and ('source_token' not in item or type(item['source_token']) is str))


def _deliver_paths(kernel, folder, names):
    delivered = 0
    for number, path in enumerate(names):
        try:
            click = _read_record(path)
            path.unlink()
        except FileNotFoundError:
            continue
        if click is None:
            log_input(kernel, folder, action='dropped malformed input')
            continue
        # A slow guest need not replay every position a pointer passed through: only the last of a run of moves matters, as on a real Mac.
        if click.get('event') == 'mouse-moved' and number + 1 < len(names):
            try:
                if (_read_record(names[number + 1]) or {}).get('event') == 'mouse-moved':
                    continue
            except FileNotFoundError:
                pass
        event = MOUSE_TYPES.get(click.get('event'))
        key = KEY_TYPES.get(click.get('event'))
        wheel = click.get('event') == 'scroll-wheel'
        if click.get('event') == 'inspect-modal':  # Diagnostic: log which window AppKit runs modally (arm64_window_close).
            import arm64_window_close
            arm64_window_close.request_inspect(kernel, int(click.get('window') or 0) if click.get('which') == 'window' else 0)
            continue
        if click.get('event') == 'reopen':  # As a click on the app's Dock icon (arm64_window_close.request_reopen).
            import arm64_window_close
            arm64_window_close.request_reopen(kernel)
            log_input(kernel, folder, action='reopen requested')
            continue
        if click.get('event') == 'open-document':  # Open a guest path through Xcode's document controller, as Open... would.
            import arm64_window_close
            if click.get('typed'):  # straight to the declared-type open (arm64_window_close 'open-typed')
                kernel.__dict__.setdefault('window_close_requests', []).append(('open-typed', str(click['path']), str(click.get('type') or '')))
            else:
                arm64_window_close.request_open(kernel, str(click['path']))
            log_input(kernel, folder, action='document open requested', path=str(click['path']))
            continue
        close = click.get('event') == 'close-window'  # A viewer's close box: arm64_window_close asks AppKit to close the window.
        if close:
            kernel.window_close_asked_at = time.time()  # a window the user closed is not brought back (reopen_when_windowless)
        if event is None and key is None and not wheel and not close:
            log_input(kernel, folder, action='dropped unknown input event')
            continue
        if key is not None and not _valid_key_envelope(click):
            log_input(kernel, folder, action='dropped key: invalid routing fields')
            continue
        queued_at = click['at']
        if time.time() - queued_at > STALE_SECONDS:  # Older than any busy spell here: not a click the user still means.
            log_input(kernel, folder, action='dropped stale click', event=click['event'], queued_at=queued_at)
            continue
        token = click.get('source_token')
        expected = source_token(kernel)
        # A replacement Xcode can reuse window1. An input from an old frame
        # must not become that new app's click (especially the licence button).
        strict = str(getattr(kernel, 'main_path', '') or '').rsplit('/', 1)[-1] == 'Xcode' or os.environ.get('LUMENWING_REQUIRE_INPUT_TOKEN') == '1'
        epoch = click.get('source_epoch')
        if token is not None and token != expected or epoch is not None and epoch != os.getpid() or strict and (token is None or expected is None or epoch is None):
            log_input(kernel, folder, action='dropped input: source token mismatch or missing', window=click['window'], queued_at=queued_at)
            continue
        server = getattr(getattr(kernel, 'launchd', None), 'windowserver', None)
        if click.get('window') == DISPLAY_WINDOW and server is not None:
            route_display_input(server, click)
        window = server.windows.get(click['window']) if server is not None else None
        if window is None:
            log_input(kernel, folder, action='dropped click: no such window yet', window=click['window'], queued_at=queued_at)
            continue
        endpoint = window.get('endpoint')
        owners = (name for name, connection in server.connections.items()
                  if endpoint is not None and endpoint in connection['endpoints'])
        owner = next(owners, None)
        if key is not None and (owner is None or next(owners, None) is not None):
            log_input(kernel, folder, action='dropped key: no unique connection', window=click['window'], queued_at=queued_at)
            continue
        if owner is None:
            raise ValueError(f"Viewer click for window {click['window']} with no connection")
        if close:
            # The pointer first, as a move: a real click on a close box is a mouse event, and it wakes AppKit's event loop, whose next
            # -nextEventMatchingMask: entry is where arm64_window_close closes the window.
            server.post_mouse_event(owner, MOUSE_TYPES['mouse-moved'], click.get('x', 0), click.get('y', 0), click['window'], click_state=0)
            import arm64_window_close
            arm64_window_close.request(kernel, click['window'])
            log_input(kernel, folder, action='close requested', window=click['window'], queued_at=queued_at)
            continue
        if wheel:
            lines = click.get('lines')
            if type(lines) is not int or lines == 0 or abs(lines) > 1000:
                raise ValueError(f'Viewer input has an impossible wheel value: {click}')
            server.post_scroll_event(owner, click['window'], click['x'], click['y'], lines)
            log_input(kernel, folder, action='delivered', event='scroll-wheel', x=click['x'], y=click['y'], window=click['window'], lines=lines, queued_at=queued_at)
        elif key is not None:
            try:
                translated = translate_key(click)
            except ValueError as error:
                vk = click.get('vk')
                log_input(kernel, folder, action=f'dropped key: {error}', window=click['window'],
                          vk=vk if type(vk) is int and 0 <= vk <= 255 else None, queued_at=queued_at)
                continue
            server.post_key_event(owner, translated.event_type, translated.code, translated.chars,
                                  click['window'], flags=translated.flags)
            log_input(kernel, folder, action='delivered', event=click['event'], code=translated.code,
                      window=click['window'], queued_at=queued_at)
        else:
            extra = {}
            if event == 5:
                extra['click_state'] = 0  # No button is down. Inferred from the public field's meaning; a move is no click.
            elif click.get('clicks') is not None:
                if click['clicks'] not in (1, 2, 3):
                    raise ValueError(f'Viewer input has an impossible click count: {click}')
                extra['click_state'] = click['clicks']
            number = server.post_mouse_event(owner, event, click['x'], click['y'], click['window'], **extra)
            log_input(kernel, folder, action='delivered', event=click['event'], x=click['x'], y=click['y'], window=click['window'], owner=owner, event_number=number, queued_at=queued_at, **extra)
        delivered += 1
    return delivered


def _poll_input_legacy(kernel):
    """Fallback polling loop used only when Linux inotify is unavailable."""
    folder = os.environ.get('LUMENWING_INPUT_DIR')
    if not folder:
        return 0
    now = time.monotonic()
    if now < getattr(kernel, 'input_next_poll', 0):
        return 0
    kernel.input_next_poll = now + 0.05
    if now >= getattr(kernel, 'input_next_request_poll', 0) or getattr(kernel, 'guest_watch', None) is not None:
        kernel.input_next_request_poll = now + 1.0
        dump_threads(kernel, folder)
        poll_input_trace(kernel, folder)
        import arm64_guest_watch
        arm64_guest_watch.poll(kernel, folder)
    try:
        names = sorted(pathlib.Path(folder) / name for name in os.listdir(folder) if name.endswith('.json') and not name.startswith('.'))
    except OSError:
        return 0
    return _deliver_paths(kernel, folder, names)


def poll_input(kernel):
    """Deliver any clicks waiting in LUMENWING_INPUT_DIR, oldest first. Returns how many were delivered."""
    delivered = _poll_input_legacy(kernel) if not is_inotify_available() else poll_input_fast(kernel, _deliver_paths, _handle_requests_fast)
    document = os.environ.get('LUMENWING_OPEN_DOCUMENT')
    if document and not kernel.__dict__.get('document_open_requested'):
        # Once Xcode has a window on screen (its launch is done): ask its document controller to open the project (capture-profiled-source.py).
        server = getattr(getattr(kernel, 'launchd', None), 'windowserver', None)
        if server is not None and any(window.get('ordered') for window in server.windows.values()):
            import arm64_window_close
            kernel.document_open_requested = True
            arm64_window_close.request_open(kernel, document)
    retry = kernel.__dict__.get('document_open_retry')
    if retry and time.time() >= retry[1]:
        import arm64_window_close
        kernel.document_open_retry = None
        arm64_window_close.request_open(kernel, retry[0])
    retry = kernel.__dict__.get('document_open_retry_typed')
    if retry and time.time() >= retry[1]:
        kernel.document_open_retry_typed = None
        kernel.__dict__.setdefault('window_close_requests', []).append(retry[0])
    reopen_when_windowless(kernel, lambda **fields: log_input(kernel, os.environ['LUMENWING_INPUT_DIR'], **fields))
    if kernel.__dict__.get('window_close_requests'):
        import arm64_window_close
        arm64_window_close.poll(kernel, lambda **fields: log_input(kernel, os.environ['LUMENWING_INPUT_DIR'], **fields))
        wake_event_loop(kernel)
    return delivered


REOPEN_AFTER = 5  # seconds with no window on screen, after one was shown
REOPEN_RETRY = 30


def reopen_when_windowless(kernel, log):
    """A Mac app with no window is still reached through its Dock icon and menu bar; this viewer shows only windows, so an app left with
    none (Xcode hides Welcome for Open... and leaves nothing on Cancel, measured 2026-12-07) could never be used again. After
    REOPEN_AFTER seconds with no window ordered, do what a Dock click does (arm64_window_close.request_reopen): Xcode shows Welcome.
    Not when the user's own close box emptied the screen in that time, and at most once per REOPEN_RETRY seconds."""
    server = getattr(getattr(kernel, 'launchd', None), 'windowserver', None)
    if server is None:
        return
    now = time.time()
    if any(window.get('ordered') for window in server.windows.values()):
        kernel.windowless_since = None
        kernel.window_was_shown = True
        return
    if not kernel.__dict__.get('window_was_shown') or kernel.__dict__.get('window_close_requests'):
        return
    since = kernel.__dict__.get('windowless_since')
    if since is None:
        kernel.windowless_since = now
        return
    asked = kernel.__dict__.get('window_close_asked_at', 0)
    if now - since < REOPEN_AFTER or now - asked < REOPEN_AFTER + 5 or now < kernel.__dict__.get('reopen_due', 0):
        return
    import arm64_window_close
    kernel.reopen_due = now + REOPEN_RETRY
    arm64_window_close.request_reopen(kernel)
    log(action='no window on screen: reopen (as a Dock click)', windowless_seconds=round(now - since, 1))


def wake_event_loop(kernel):
    """An idle AppKit sits inside -nextEventMatchingMask:, and arm64_window_close runs its requests only on that method's next entry: a
    pointer move over an ordered window (where the pointer already is, so nothing changes under it) makes AppKit return and call it
    again. At most once a second while requests wait (a queued open stayed unrun on an idle Xcode, measured 2026-12-07)."""
    if kernel.__dict__.get('window_close_running') or time.time() < kernel.__dict__.get('wake_due', 0):
        return
    kernel.wake_due = time.time() + 1
    server = getattr(getattr(kernel, 'launchd', None), 'windowserver', None)
    if server is None:
        return
    # An ordered window first; with none on screen (reopen_when_windowless), any placed window of the app: AppKit still returns the event.
    candidates = sorted(server.windows.items(), key=lambda item: not item[1].get('ordered'))
    for ident, window in candidates:
        if window.get('origin') is not None and window.get('endpoint') is not None:
            owner = next((name for name, connection in server.connections.items() if window['endpoint'] in connection['endpoints']), None)
            if owner is not None:
                server.post_mouse_event(owner, MOUSE_TYPES['mouse-moved'], 0, 0, ident, click_state=0)
                return
