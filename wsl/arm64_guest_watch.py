"""Read only: what real code says and does around one action, for a run that goes quiet.

Opt-in by files beside the input folder. Nothing is patched and no guest state changes: hooks read registers and memory, and write to <live>/guest-watch.txt.
- watch-on: real os_log calls with their real format strings and arguments, real ObjC exceptions, real Swift throws, real XPC service names. These are rare, so the cost is small.
- messages-on: every real objc_msgSend as class and selector, to <live>/guest-messages.txt. This one slows the guest, so remove the file to end it.
A failure here is written down and never reaches the guest."""
import os
import pathlib
import struct
import time

MESSAGE_LIMIT = 4000000
WATCH_LIMIT = 200000
NOISE = {b'retain', b'release', b'autorelease', b'alloc', b'init', b'class', b'self', b'dealloc', b'hash', b'isEqual:', b'isEqualToString:', b'length', b'count', b'objectForKey:',
         b'characterAtIndex:', b'allocWithZone:', b'copyWithZone:', b'copy', b'respondsToSelector:', b'isKindOfClass:', b'objectAtIndex:', b'countByEnumeratingWithState:objects:count:',
         b'_fastCStringContents:', b'_fastCharacterContents', b'getCharacters:range:', b'_cfTypeID', b'isProxy', b'zone', b'objectAtIndexedSubscript:', b'objectForKeyedSubscript:'}
WATCHED = {'libsystem_trace.dylib': ('__os_log_impl', '__os_log_error_impl', '__os_log_fault_impl', '__os_log_debug_impl'),
           'libobjc.A.dylib': ('_objc_exception_throw',),
           'libswiftCore.dylib': ('_swift_willThrow', '_swift_willThrowTypedImpl'),
           'libxpc.dylib': ('_xpc_connection_create_mach_service', '_xpc_connection_create')}
MESSAGE_SYMBOLS = {'libobjc.A.dylib': ('_objc_msgSend', '_objc_msgSendSuper2')}


def decode_log_arguments(read_memory, read_text, buffer, size):
    """Real os_log's encoded arguments: a summary byte, a count byte, then a descriptor byte, a size byte and the data for each. Scalars come back as numbers, %s as text and %@ as the pointer's text when it reads as a string."""
    if not buffer or size < 2 or size > 65536:
        return []
    raw = read_memory(buffer, size)
    position, out = 2, []
    for _ in range(raw[1]):
        if position + 2 > len(raw):
            break
        kind, length = raw[position] >> 4, raw[position + 1]
        data = raw[position + 2:position + 2 + length]
        position += 2 + length
        value = int.from_bytes(data, 'little') if data else 0
        if kind == 0:
            out.append(value)
        elif kind == 2 and length == 8:
            out.append(read_text(value))
        elif kind == 4 and length == 8:
            out.append(read_text(value, True))
        else:
            out.append(f'kind{kind}:{data.hex()}')
    return out


class Watch:
    def __init__(self, kernel, folder):
        self.kernel = kernel
        self.machine = kernel.machine
        self.live = pathlib.Path(folder).parent
        self.log = open(self.live / 'guest-watch.txt', 'a', encoding='utf8', errors='replace')
        self.lines = 0
        self.hooks = []
        self.message_hooks = []
        self.message_stream = None
        self.message_count = 0
        self.message_addresses = []
        self.classes = {}
        self.selectors = {}
        self.names = None
        self.failed = False

    def write(self, text):
        if self.lines >= WATCH_LIMIT:
            return
        self.lines += 1
        self.log.write(time.strftime('%H:%M:%S ') + text + '\n')
        self.log.flush()

    def memory(self, address, size):
        return bytes(self.machine.mem_read(address & ((1 << 48) - 1), size))

    def word(self, address):
        return struct.unpack('<Q', self.memory(address, 8))[0]

    def cstring(self, address, limit=400):
        from unicorn import UcError
        out = b''
        while len(out) < limit:
            # Page by page, because a short string can end just before unmapped memory.
            step = min(limit - len(out), 4096 - (address + len(out)) % 4096)
            try:
                chunk = self.memory(address + len(out), step)
            except UcError:
                break
            end = chunk.find(b'\0')
            if end >= 0:
                return out + chunk[:end]
            out += chunk
        return out

    def loader(self):
        loader = getattr(getattr(self.kernel.read, '__self__', None), 'loader', None)
        if loader is None:
            import gc
            import arm64_dyld
            loader = next((item for item in gc.get_objects() if isinstance(item, arm64_dyld.Loader)), None)
        return loader

    def name(self, address):
        import arm64_progress
        if self.names is None:
            self.names = arm64_progress.Symbols(self.loader())
        entry = self.names.name(address & ((1 << 40) - 1))
        return f"{entry.get('image', '?')}!{entry.get('name', entry['address'])}"

    def stack(self, depth=14):
        from unicorn import UcError
        from unicorn.arm64_const import UC_ARM64_REG_FP, UC_ARM64_REG_LR
        frames = [self.name(self.machine.reg_read(UC_ARM64_REG_LR))]
        fp = self.machine.reg_read(UC_ARM64_REG_FP)
        while len(frames) < depth and fp and not fp & 15:
            try:
                parent, link = struct.unpack('<QQ', self.memory(fp, 16))
            except UcError:
                break
            if link:
                frames.append(self.name(link))
            if parent <= fp or parent - fp > 8 * 1024 * 1024:
                break
            fp = parent
        return frames

    def object_text(self, pointer):
        """A real NSString's characters when the pointer reads as one, a real NSError's domain and code when it reads as one of those, else its class. Reads only, and calls nothing in the guest."""
        from unicorn import UcError
        if not pointer:
            return 'nil'
        if pointer >> 63:
            return f'tagged:{pointer:#x}'
        try:
            cls = self.class_name(pointer)
            lowered = cls.lower()
            if 'string' in lowered:
                return self.cf_string(pointer) or cls
            if 'error' in lowered:
                return f'{cls} domain={self.object_text(self.word(pointer + 24))} code={self.word(pointer + 16)} userInfo={self.class_name(self.word(pointer + 32)) if self.word(pointer + 32) else None}'
            return f'<{cls} {pointer:#x}>'
        except (UcError, struct.error, ValueError) as problem:
            return f'{pointer:#x}?{problem}'

    def cf_string(self, pointer):
        """The real CFString layouts: flags at +8, then the characters inline or by a pointer, with an inline length byte if the flags say so."""
        flags = self.memory(pointer + 8, 1)[0]
        inline = not flags & 0x60
        has_length_byte = bool(flags & 0x04)
        unicode_text = bool(flags & 0x10)
        if inline:
            if has_length_byte:
                size = self.memory(pointer + 16, 1)[0]
                data = self.memory(pointer + 17, min(size, 400))
            else:
                size = self.word(pointer + 16)
                data = self.memory(pointer + 24, min(size * (2 if unicode_text else 1), 400))
        else:
            where, size = self.word(pointer + 16), self.word(pointer + 24)
            if has_length_byte:
                where += 1
            data = self.memory(where, min(size * (2 if unicode_text else 1), 400))
        return data.decode('utf-16-le' if unicode_text else 'utf8', 'replace')

    def class_name(self, pointer):
        """The real class's name from its real class_ro_t, read directly. '+' marks a class receiver. Swift classes can have no plain name: then the class address stands in."""
        isa = self.word(pointer) & 0x7ffffffff8
        known = self.classes.get(isa)
        if known is not None:
            return known
        bits = self.word(isa + 32) & 0x0f007ffffffffff8
        first = struct.unpack('<I', self.memory(bits, 4))[0]
        ro = bits
        if first >> 31:  # RW_REALIZED: this is class_rw_t, with ro or an extension at +8.
            pointed = self.word(bits + 8)
            ro = self.word(pointed & ~1) if pointed & 1 else pointed
        flags = struct.unpack('<I', self.memory(ro, 4))[0]
        text = self.cstring(self.word(ro + 24), 120).decode('utf8', 'replace') or f'{isa:#x}'
        if flags & 1:
            text = '+' + text
        if len(self.classes) < 200000:
            self.classes[isa] = text
        return text

    def guarded(self, action):
        def hook(uc, address, size, user):
            try:
                action()
            except Exception as problem:  # Observing must never disturb the guest.
                if not self.failed:
                    self.failed = True
                    self.write(f'watch problem (shown once): {problem!r}')
        return hook

    def on_log(self):
        from unicorn.arm64_const import UC_ARM64_REG_LR, UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5
        m = self.machine
        kind, form, buffer, size = m.reg_read(UC_ARM64_REG_X2) & 255, m.reg_read(UC_ARM64_REG_X3), m.reg_read(UC_ARM64_REG_X4), m.reg_read(UC_ARM64_REG_X5) & 0xffffffff
        text = self.cstring(form).decode('utf8', 'replace')

        def read_text(pointer, is_object=False):
            return self.object_text(pointer) if is_object else self.cstring(pointer, 200).decode('utf8', 'replace')
        arguments = decode_log_arguments(self.memory, read_text, buffer, size)
        self.write(f'os_log type={kind:#x} thread={self.kernel.current.ident} from={self.name(m.reg_read(UC_ARM64_REG_LR))} | {text} | {arguments}')

    def on_exception(self):
        from unicorn.arm64_const import UC_ARM64_REG_X0
        exception = self.machine.reg_read(UC_ARM64_REG_X0)
        self.write(f'EXCEPTION thread={self.kernel.current.ident} {self.object_text(exception)} name={self.object_text(self.word(exception + 8))} reason={self.object_text(self.word(exception + 16))} stack={self.stack()}')

    def on_swift_throw(self):
        self.write(f'swift throw thread={self.kernel.current.ident} stack={self.stack(6)}')

    def on_xpc(self):
        from unicorn.arm64_const import UC_ARM64_REG_X0
        name = self.machine.reg_read(UC_ARM64_REG_X0)
        if not name: return  # xpc_connection_create(NULL, ...): an anonymous listener, no name to show
        self.write(f'xpc service {self.cstring(name).decode("utf8", "replace")} thread={self.kernel.current.ident} stack={self.stack(14)}')

    def on_message(self):
        from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X1
        m = self.machine
        selector = m.reg_read(UC_ARM64_REG_X1)
        text = self.selectors.get(selector)
        if text is None:
            text = self.selectors[selector] = self.cstring(selector, 200)
        if text in NOISE:
            return
        receiver = m.reg_read(UC_ARM64_REG_X0)
        if not receiver:
            cls = '-'
        elif receiver >> 63:
            cls = 'tagged'
        else:
            try:
                cls = self.class_name(receiver)
            except Exception:  # Some real receivers have no plain class to read: the selector is still worth keeping.
                cls = '?'
        self.message_stream.write(f'{self.kernel.current.ident} {cls} {text.decode("utf8", "replace")}\n')
        self.message_count += 1
        if self.message_count % 5000 == 0:
            self.message_stream.write(f'# {time.strftime("%H:%M:%S")}\n')
            self.message_stream.flush()

    def find(self, wanted):
        import arm64_progress
        found = {}
        # Images and their symbol tables are immutable. Repeated watch
        # installs during dyld startup must not rescan thousands of names
        # or reread their shared string table for each newly loaded image.
        cache = self.__dict__.setdefault('_find_symbols', {})
        for image in self.loader().images:
            names = wanted.get(str(image.path).rsplit('/', 1)[-1])
            if not names:
                continue
            entry = cache.setdefault(id(image), (image, {}))[1]
            missing = set(names) - entry.keys()
            trie = getattr(image, 'export_trie', None)
            for text in tuple(missing):
                record = trie.get(text) if trie is not None else None
                if record is not None and not record['flags'] & 8 and record['resolver'] is None:
                    entry[text] = record['address']
                    missing.remove(text)
            if missing:
                table = arm64_progress.Table(image)
                for address, strx in zip(table.addresses, table.strings):
                    text = table.text(strx)
                    if text in missing:
                        entry[text] = address
                for text in missing:
                    entry.setdefault(text, None)
            for text in names:
                if entry[text] is not None:
                    found[text] = entry[text]
                    continue
                # Real objc_msgSend has no value in libobjc's symbol table, only an export.
                # Reexports can become resolvable as dependencies load, so
                # this fallback's misses are deliberately not cached.
                import arm64_dyld
                address = arm64_dyld.find_export(image, text)
                if address is not None:
                    found[text] = address
        return found

    def forget_translation(self, addresses):
        # The shared worker updates translated pages when its hook policy changes.
        if getattr(self.machine, 'macrun_shared_backend', False):
            return
        # Unicorn must forget translations emitted before the hook policy changed.
        for address in addresses:
            self.machine.ctl_remove_cache(address, address + 4)

    def install(self):
        from unicorn import UC_HOOK_CODE
        found = self.find(WATCHED)
        actions = {'__os_log_impl': self.on_log, '__os_log_error_impl': self.on_log, '__os_log_fault_impl': self.on_log, '__os_log_debug_impl': self.on_log,
                   '_objc_exception_throw': self.on_exception, '_swift_willThrow': self.on_swift_throw, '_swift_willThrowTypedImpl': self.on_swift_throw,
                   '_xpc_connection_create_mach_service': self.on_xpc, '_xpc_connection_create': self.on_xpc}
        for text, address in found.items():
            self.hooks.append(self.machine.hook_add(UC_HOOK_CODE, self.guarded(actions[text]), begin=address, end=address))
        self.forget_translation(found.values())
        missing = sorted(set(sum(WATCHED.values(), ())) - set(found))
        self.write(f'watch on: {sorted(found)}; not found: {missing}')

    def messages_on(self):
        from unicorn import UC_HOOK_CODE
        found = self.find(MESSAGE_SYMBOLS)
        self.message_stream = open(self.live / 'guest-messages.txt', 'a', encoding='utf8', errors='replace', buffering=1 << 20)
        self.message_stream.write(f'# on {time.strftime("%H:%M:%S")}\n')
        self.message_addresses = list(found.values())
        hook = self.guarded(self.on_message)
        self.message_hooks = [self.machine.hook_add(UC_HOOK_CODE, hook, begin=address, end=address) for address in self.message_addresses]
        self.forget_translation(self.message_addresses)
        self.write(f'messages on: {sorted(found)}')

    def messages_off(self, why):
        for hook in self.message_hooks:
            self.machine.hook_del(hook)
        self.message_hooks = []
        self.forget_translation(self.message_addresses)
        self.message_stream.write(f'# off {time.strftime("%H:%M:%S")} {why}\n')
        self.message_stream.close()
        self.message_stream = None
        self.write(f'messages off, {self.message_count} kept: {why}')


def read_points(watch):
    """watch-at.json: [["0x1c2d364e8", "after InitializeFileSystemVolume"], ...]. Logs x0, x1, x2 each time real code passes one of these real addresses. Reads only. Each address is added once."""
    import json
    from unicorn import UC_HOOK_CODE
    from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2
    path = watch.live / 'watch-at.json'
    if not path.exists():
        return
    known = watch.__dict__.setdefault('points', set())
    for text, label in json.loads(path.read_text()):
        if '+' in text:
            # "Image+0xoffset": relative to an image's load address, which can differ from run to run. Waits until that image is loaded.
            name, offset = text.split('+', 1)
            loader = watch.loader()
            image = next((i for i in getattr(loader, 'images', []) if str(getattr(i, 'path', '')).endswith('/' + name)), None) if loader else None
            if image is None or getattr(image, 'slide', None) is None:
                continue
            address = image.slide + int(offset, 16)
        else:
            address = int(text, 16)
        if address in known:
            continue
        known.add(address)

        def seen(label=label, address=address):
            m = watch.machine
            watch.write(f'at {address:#x} {label}: x0={m.reg_read(UC_ARM64_REG_X0):#x} x1={m.reg_read(UC_ARM64_REG_X1):#x} x2={m.reg_read(UC_ARM64_REG_X2):#x} thread={watch.kernel.current.ident}')
            if 'MEM:' in label:
                import re
                for where, size in re.findall(r'MEM:(0x[0-9a-f]+):(\d+)', label):
                    watch.write(f'  mem {where} {watch.memory(int(where, 16), int(size)).hex()}')
            if 'REGS' in label:
                import unicorn.arm64_const as regs
                values = {n: m.reg_read(getattr(regs, f'UC_ARM64_REG_X{n}')) for n in range(8, 29)}
                watch.write('  regs ' + ' '.join(f'x{n}={v:#x}' for n, v in values.items()))
                for n in (21, 26, 17):
                    try:
                        watch.write(f'  x{n} points to {watch.memory(values[n], 64).hex()}')
                    except Exception as problem:
                        watch.write(f'  x{n} unreadable {problem!r}')
            if 'DUMP' in label:
                from unicorn.arm64_const import UC_ARM64_REG_X3, UC_ARM64_REG_X4
                watch.write(f'  buffer {watch.memory(m.reg_read(UC_ARM64_REG_X4), 96).hex()}')
                watch.write(f'  attrlist {watch.memory(m.reg_read(UC_ARM64_REG_X3), 24).hex()} x2={m.reg_read(UC_ARM64_REG_X2):#x}')
            if 'SP80' in label:
                from unicorn.arm64_const import UC_ARM64_REG_SP
                sp = m.reg_read(UC_ARM64_REG_SP)
                watch.write(f'  flags at sp+80 {watch.word(sp + 80):#x}, sp+72 {watch.word(sp + 72):#x}')
            if 'STACK' in label:
                watch.write(f'  stack {watch.stack(14)}')
            if 'BEGIN' in label:
                watch.logging = watch.kernel.current.ident
            elif 'END' in label:
                watch.logging = None
        watch.machine.hook_add(UC_HOOK_CODE, watch.guarded(seen), begin=address, end=address)
        watch.forget_translation([address])
        watch.write(f'watching {address:#x} {label}')


def watch_system_calls(watch):
    """calls-on: every BSD call between a BEGIN point and an END point, with the answer this kernel gave. It wraps only the method that records a call, and changes no answer."""
    kernel = watch.kernel
    if getattr(watch, 'calls_recorded', False) or not (watch.live / 'calls-on').exists():
        return
    watch.calls_recorded = True
    record = kernel.record
    last = [None]

    def logged(event):
        # A call's event is filled in as the call finishes, so it is written when the next one begins. Only between a BEGIN point and an END point, on the thread that hit BEGIN.
        try:
            if last[0] is not None:
                watch.write(f'call {str({k: v for k, v in last[0].items() if k not in ("kind", "thread", "at", "pc", "arguments")})[:1400]}')
                last[0] = None
            if watch.__dict__.get('logging') == kernel.current.ident and isinstance(event, dict) and event.get('kind') == 'bsd':
                last[0] = event
        except Exception:
            pass
        return record(event)
    kernel.record = logged
    watch.write('system calls watched')


def poll(kernel, folder):
    """Called with the input poll. Turns the hooks on or off by the request files. Never raises: a watch problem must not become a stop."""
    live = pathlib.Path(folder).parent
    watch = getattr(kernel, 'guest_watch', None)
    try:
        if watch is None:
            if not (live / 'watch-on').exists():
                return
            watch = kernel.guest_watch = Watch(kernel, folder)
            watch.install()
        read_points(watch)
        watch_system_calls(watch)
        wanted = (live / 'messages-on').exists() and watch.message_count < MESSAGE_LIMIT
        if wanted and watch.message_stream is None:
            watch.messages_on()
        elif not wanted and watch.message_stream is not None:
            watch.messages_off('limit reached' if watch.message_count >= MESSAGE_LIMIT else 'request removed')
    except Exception as problem:
        try:
            with open(live / 'guest-watch.txt', 'a') as log:
                log.write(f'{time.strftime("%H:%M:%S")} watch could not change: {problem!r}\n')
            for name in ('watch-on', 'messages-on'):
                if (live / name).exists():
                    os.unlink(live / name)
        except OSError:
            pass
