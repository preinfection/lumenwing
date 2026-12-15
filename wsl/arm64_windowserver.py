import guest_clock as guest_time
"""WindowServer stand-in, serving requests made by unmodified Apple clients.

No window is displayed until a client creates one and supplies its real pixels.
Unknown requests stop with their captured wire data instead of inventing replies.
"""
import json,os,plistlib,struct,time
from arm64_mach import HostRegion

class ServerRegion(HostRegion):
    def release(self,offset,size):
        # A client unmapping its alias must not discard the server's backing
        # pages. The server retains this small object for its own lifetime.
        pass

class WindowServer:
    HID_BUTTON_STATE_OFFSET = 0x194

    def __init__(self,kernel):
        self.kernel=kernel;self.connections={};self.windows={}
        self.event_number=0
        self.mouse_presses={}
        self.hid_buttons=bytearray(32)
        self.cursor_position=(0.0,0.0)
        # This server hosts one ordinary desktop on its one display. Space IDs
        # are server-owned identities; ordering adds a window to that desktop.
        self.desktop_space=1;self.desktop_members=set()
        self.audit=struct.pack('<8I',0xffffffff,0,0,0,0,2,0,1)
        self.port=self.new_service(self.handle)

    def new_service(self,handler):
        name=self.kernel.new_port('service',receive=True,send=False,handler=handler,audit=self.audit)
        self.kernel._port(name)
        return name

    def console_devices_message(self,message):
        """The console-devices port handed out by 29014. No message to it has been read or seen; stop by name."""
        self.kernel.record(dict(kind='windowserver',port='console-devices',id=message['id'],body=message['body'].hex()))
        raise ValueError(f'Message {message["id"]} to the console-devices port is not implemented')
    def memory_alive(self,names):
        """Whether these memory-object ports still exist. A port goes away when its last client mapping drops its send right; measured 2026-11-29 when
        real SimulatorTrampoline, a second AppKit client, asked for the shared state after Xcode had mapped it."""
        return all(self.kernel.ports.get(name) is not None and self.kernel.ports[name].get('kind')!='dead' for name in names)
    def new_memory(self,size,role,protection=1):
        span=(size+self.kernel.PAGE-1)&~(self.kernel.PAGE-1)
        region=ServerRegion(span,False)
        name=self.kernel.new_port('memory_object',receive=True,send=False,region=region,size=span,protection=protection,role=role,server_held=True)
        self.kernel._port(name)
        return name

    # The one display this server presents: the Windows host window it will draw into. Size, refresh, id, UUID and menu
    # bar height are this server's own choices (not measured from a Mac); everything else unnamed is sent as 0.
    DISPLAY=dict(id=1,width=1280,height=800,scale=1.0,refresh=60.0,menubar=24,
                 uuid=bytes.fromhex('6d616372756e2d646973706c61790001'))   # 'macrun-display' + 0x0001
    MODE_KEY=struct.pack('<4I',1,0,0,0)
    def display_mode(self):
        # Mode entry, mode version 6, in the reader's exact order (0x1828299a8..0x182829c84). Fields named from the
        # converter 0x182697ebc and the dictionary builder 0x18269afd0 (keys Width, kCGDisplayPixelsWide, ...).
        d=self.DISPLAY;w,h=int(d['width']*d['scale']),int(d['height']*d['scale'])
        out=struct.pack('<I',6)                                             # m+0 version
        # The public mode number is the zero-based index, distinct from the
        # IODisplayModeID. SLSGetCurrentDisplayMode (0x18282dcdc) returns +4;
        # SLSGetDisplayModeDescription (0x182697f58) uses it as an array index.
        # Advertising 1 with one mode made that lookup fail and left the
        # real CALocalDisplay refresh interval at zero, disabling scroll timers.
        out+=struct.pack('<IIIIf',0,1,0,0,d['refresh'])                     # m+4 mode index 0, m+8 IODisplayModeID 1, m+12 flags, m+16 IOFlags, m+20 refresh
        out+=struct.pack('<IIIII',w,h,d['width'],d['height'],w*4)           # m+28/32 pixels wide/high, m+36/40 points, m+44 row bytes
        out+=struct.pack('<IIf',72,72,d['scale'])                           # m+48/52 resolutions (72 dpi, inferred), m+56 resolution (scale)
        out+=bytes(1)                                                         # m+64 name: empty C string
        out+=struct.pack('<IIIIB',0,32,8,3,0)                               # m+88 depth format (0, unknown), bpp, bps, spp; m+104 must be 0
        out+=struct.pack('<I',1)+self.MODE_KEY                              # v>=1: one 16-byte key (matched by the display's current key)
        out+=struct.pack('<B',0)+struct.pack('<I',0)+struct.pack('<B',0)    # v>=2 m+105, v>=3 m+24, v>=4 m+112
        out+=struct.pack('<BI',0,0)+struct.pack('<B',0)                     # v>=5 m+106, m+108; v>=6 m+113
        return out
    def display_records(self):
        # Display record, version 10, in the reader's exact order (0x182829720..0x18282a18c); named fields from SkyLight
        # getters: +4 id (lookup 0x182697574, with +24==+32), +88 bounds (when +308!=1), +317 bit0 main display,
        # +368 current mode index, +200 menu bar height, +208/+216 corner radii, +321/+325..+329 capability flags.
        d=self.DISPLAY;bounds=struct.pack('<4d',0.0,0.0,float(d['width']),float(d['height']))
        out=struct.pack('<II',10,d['id'])                                   # rec+0 version, rec+4 display id
        out+=struct.pack('<13I',*([0]*13))                                  # rec+8,12,24,28,32..64 (unnamed; +24==+32)
        out+=d['uuid']                                                      # rec+68 UUID
        out+=bounds+bounds+bytes(32)+bytes(16)                              # rec+88 bounds, +120 alternate, +152 rect, +184 pair
        flags=bytearray(20)
        # Actual active-list predicate 0x182697cbc: +318==1, +310==1,
        # +313 bit0 clear and +305 bit0 clear. Online-list predicate
        # 0x182699fb8 reads +318; main-display sorting reads +317.
        # The server's display is online and active, not merely designated main.
        for offset in (310,317,318):flags[offset-304]=1
        out+=bytes(flags)
        out+=struct.pack('<III',0,0,1)                                      # rec+332, rec+336, mode count
        out+=self.display_mode()
        out+=struct.pack('<I',0)+self.MODE_KEY                              # rec+368 current mode index 0; v>=1 current mode key
        out+=bytes(32)                                                      # v>=2 rect rec+272
        out+=struct.pack('<I',d['menubar'])                                 # v>=3 rec+200 menu bar height
        out+=struct.pack('<B',0)+struct.pack('<BQ',0,0)+struct.pack('<B',0) # v>=4 +325; v>=5 +326, u64 +16; v>=6 +327
        out+=struct.pack('<QQ',0,0)+bytes(32)                               # v>=7 +216, +208 corner radii; v>=8 rect +240
        out+=struct.pack('<BBB',0,0,0)                                      # v>=9 +328, +329; v>=10 +321
        return [out]
    # The display-changed seed SkyLight compares (SLSDisplayChangedSeed 0x18282abb0 reads display-state st+16, which
    # this server's 34003 reply sends as 0). No display change has happened, so the seed is 0.
    DISPLAY_CHANGED_SEED=0
    REGION_OPERATIONS=frozenset(('SetWindowOpaqueShape','SetWindowShape','SetWindowEventShape','SetWindowDirectTouchEventShape',
        'SetWindowResizeEventShape','SetWindowDirectTouchResizeEventShape','SetWindowTouchCornerResizeRegion'))
    def post_connection_notification(self,owner,kind,data):
        """Deliver one connection notification the way 27.2 WindowServer does, read from SkyLight's server half:
        WSPostNotificationToConnection (0x1827f0654) builds a note {u32 type, u32 sequence (a server-wide counter,
        incremented per note), u32 0, data}; WSConnectionWriteNotifyDatagram (0x1828d19a4) writes it only if the type is
        in the connection's registered sets (30378/30379); write_datagram (0x1828d1aa0) appends a record {u32 datagram type 1,
        u32 note length, note} to the connection's buffer. The client takes the buffer in CGSSnarfAndDispatchDatagrams
        (0x18269bebc) by asking with 30117; see that handler. The real server also pings the client that datagrams are
        available (send_datagram_available_ping 0x1828d7714); not sent here yet, so they wait for the client's next event pull.
        Returns True if queued, False if the connection did not register the type."""
        registered=set()
        for (connection,_),types in getattr(self,'requested_notifications',{}).items():
            if connection==owner:registered|=types
        if kind not in registered:return False
        self.notification_sequence=getattr(self,'notification_sequence',0)+1
        note=struct.pack('<III',kind,self.notification_sequence,0)+bytes(data)
        self.queue_datagram(owner,1,note)
        self.kernel.record(dict(kind='notification',type=kind,sequence=self.notification_sequence,connection=owner,data=bytes(data).hex(),action='queued for 30117'))
        return True
    def update_unobscured(self):
        """Connection notifications 1319 and 1318, a layer context's region of interest became unoccluded or occluded. Real AppKit's NSOcclusionDetectionView registers both, and its real clickjacking guard keeps a real save panel's default button off until 1319 arrives for its context: reason 2 of -[NSOcclusionDetectionView occlusionReason], measured on a real NSLocalSavePanel. Layout from the real sender, recalculate_unobscured_state at SkyLight 0x182a8aa9c, and the real handlers at AppKit 0x18aa754c0 and 0x18aa7565c: 16 bytes, u32 context, u32 0, u64 mach_absolute_time as a token.
        Inferred, labelled, as for 912 above: on this server's one display and one desktop, with no overlap computed, an ordered-in window's region is uncovered. The real server compares the region with what lies above it; 30479 checks the issued token."""
        told=self.__dict__.setdefault('unobscured_told',set())
        tokens=self.__dict__.setdefault('unobscured_tokens',{})
        for ident,window in self.windows.items():
            context=window.get('layer_context')
            if not context:continue
            visible=bool(window.get('visible'))
            if visible==(context in told):continue
            owner=next((n for n,c in self.connections.items() if window['endpoint'] in c['endpoints']),None)
            if owner is None:continue
            token=guest_time.mach_ticks()
            if self.post_connection_notification(owner,1319 if visible else 1318,struct.pack('<IIQ',context,0,token)):
                if visible:told.add(context);tokens[context]=token
                else:told.discard(context);tokens.pop(context,None)
    def queue_datagram(self,owner,datagram_type,payload):
        """write_datagram (0x1828d1aa0): append {u32 type, u32 length, payload} to the connection's buffer, which 30117 hands
        over and empties. When the buffer was empty, ping the client the way send_datagram_available_ping (0x1828d7714)
        does: a bare 24-byte message, id 0, bits 0x13 (COPY_SEND remote; constant at 0x182c2b5f0), sent to the connection's
        port with SEND_TIMEOUT 0, so a full queue drops it. Rate, read from write_datagram (0x1828d1cd0..cf4): no new ping
        while one is outstanding (+76) and under 10 s old (+32); so a write into an undrained buffer pings again once the
        last ping is 10 s old. Draining with 30117 (the buffer emptied) ends the outstanding ping.
        INFERRED, labelled: the real destination is [CGXConnection+24]; here that is 32000's first right, the port the client
        added to its run-loop port sets (measured, occl-2/6; SLSGetEventPort returns it, measured dgram-t1)."""
        import time as _time
        connection=self.connections[owner]
        buffer=connection.setdefault('datagrams',bytearray())
        was_empty=not buffer
        buffer.extend(struct.pack('<II',datagram_type,len(payload))+bytes(payload))
        now=guest_time.monotonic_ns()  # host ns: only this server compares it
        last=connection.get('ping_sent_ns')
        if not was_empty and last is not None and now-last<10_000_000_000:return
        from arm64_ipc import Message
        port=connection['rights'][0]['name']
        target=self.kernel.ports.get(port)
        if target is None or target.get('kind')=='dead':
            self.kernel.record(dict(kind='datagram-ping',connection=owner,port=hex(port),sent=False,reason='port gone'));return
        if self.kernel._full(port):
            self.kernel.record(dict(kind='datagram-ping',connection=owner,port=hex(port),sent=False,reason='queue full (send timeout 0)'));return
        endpoint=connection['endpoints'][0]
        audit=self.kernel.ports.get(endpoint,{}).get('audit') or self.kernel._audit()
        # The sender's bits 0x13 (COPY_SEND) arrive as a simple header whose local field is PORT_SEND (17), as xnu copies it out.
        self.kernel._enqueue(port,Message(0,port,0,0,0,b'',destination_type=17,sender_audit=audit))
        connection['ping_sent_ns']=now
        self.kernel.record(dict(kind='datagram-ping',connection=owner,port=hex(port),sent=True))
        self.notification_ports=getattr(self,'notification_ports',set())|{port};self.record_notification_port_state()
    MOUSE_EVENT_TYPES=frozenset((1,2,3,4,5,6,7,25,26,27))
    @staticmethod
    def encode_event_record(event_type,location,window_location,time_ns,flags,window,connection,mouse):
        """SLSEventRecord as SLS::TokenizedCoding version 2, read from `_SLEventRecordCreateData` 0x1827635d8 / block
        0x182772434 (see outputs/claude-3/event-record-notes.md) and MATCHED BYTE FOR BYTE against Apple's own encoder:
        real CGEventCreateMouseEvent + CGEventCreateData in work/claude-3/cgevent/probe.py run cg-2 (bytes kept in the test).
        Big-endian u32 version 2, then tokens count<<16|kind<<12|id (kind 4 u32, 0 u64, C f32) + values, in the encoder's
        order: 53/54 (0), 55 type, 56 location and 57 window location (two f32), 58 time (u64), 59/51/52 (+56/+60/+64:
        flags, window, connection; names INFERRED), 106/107 (0); mouse block (types 1-7, 25-27; jump table 0x1826a8588),
        whose ids are the public CGEventField numbers: 7 subtype, 0 event number, 1 click state, 2 pressure, 3 button,
        4/5 deltas, 6 instant mouser, 89/90, 91/92 window under the pointer / that can handle it, 108; then 60 (u32),
        61/62 (u64), 63 (u32), which the encoder writes after the mouse block. `mouse` maps ids to values; absent ids are
        0, except 108, whose default is 1 because Apple's encoder writes 1 for a fresh mouse event (measured cg-2;
        meaning not read). Real CoreGraphics decodes this stream (cg-2: type, location, fields 0-3, 91, 92 as sent)."""
        def u32(ident,value):return struct.pack('>II',0x14000|ident,value&0xffffffff)
        def u64(ident,value):return struct.pack('>IQ',0x10000|ident,value&0xffffffffffffffff)
        def point(ident,p):return struct.pack('>Iff',0x2C000|ident,float(p[0]),float(p[1]))
        out=struct.pack('>I',2)+u32(53,0)+u32(54,0)+u32(55,event_type)+point(56,location)+point(57,window_location)
        out+=u64(58,time_ns)+u32(59,flags)+u32(51,window)+u32(52,connection)+u32(106,0)+u32(107,0)
        values={108:1};values.update(mouse)
        for ident in (7,0,1,2,3,4,5,6,89,90,91,92,108):out+=u32(ident,values.get(ident,0))
        out+=u32(60,values.get(60,0))+u64(61,values.get(61,0))+u64(62,values.get(62,0))+u32(63,values.get(63,0))
        return out
    @staticmethod
    def encode_process_event(event_type,time_ns,first=0,second=0,other_psn=(0,0)):
        """The record real PostCGSEventToProcess (SkyLight 0x1826bb890) builds for a front-process change, type 20 (0x14) to the new front process and 19 (0x13) to the old,
        as Apple's own encoder writes it: work/claude-2/activation-probe.py, matched byte for byte in the test. Record +48 time, +56 and +138 `first`, +60 `second`, +140 and +144 the other process's PSN."""
        def u32(ident,value):return struct.pack('>II',0x14000|ident,value&0xffffffff)
        def u64(ident,value):return struct.pack('>IQ',0x10000|ident,value&0xffffffffffffffff)
        def point(ident):return struct.pack('>Iff',0x2C000|ident,0.0,0.0)
        out=struct.pack('>I',2)+u32(53,0)+u32(54,0)+u32(55,event_type)+point(56)+point(57)+u64(58,time_ns)+u32(59,first)+u32(51,second)+u32(52,0)+u64(0xa9,time_ns)+u32(106,0)+u32(107,0)
        out+=u32(64,0)+u32(65,first)+u32(66,other_psn[0])+u32(67,other_psn[1])
        for ident in range(68,76):out+=u32(ident,0)
        return out
    def publish_pointer_position(self,point):
        """Keep SkyLight's shared position in sync with the event's display point.

        SLSCurrentInputPointerPosition (0x1826f0b28) widens two floats at
        the start of the first 32006 mapping. SLSGetWindowMouseLocation
        (0x1829b8ae8) subtracts the window origin from that global point.
        """
        self.cursor_position=point
        pages=getattr(self,'shared_state',())
        if pages and self.memory_alive(pages[:1]):
            self.kernel.ports[pages[0]]['region'].write(0,struct.pack('<ff',*point))

    def post_mouse_event(self,owner,event_type,x,y,window,button=0,click_state=1,flags=0):
        """A real mouse event for connection `owner`, as event datagram type 0 (event_datagram_handler 0x1827f6afc accepts
        only type 0), at window-relative point (x, y) in points, top-left origin. Only called when a viewer asks for a
        click: this server never invents input. Pressure 255 for a button-down and 0 otherwise is INFERRED (classic
        CGSEventRecord). Returns the event number."""
        if event_type not in self.MOUSE_EVENT_TYPES:raise ValueError(f'Mouse event type {event_type} is not a mouse type')
        if window not in self.windows:raise ValueError(f'Mouse event for unknown window {window}')
        # publish_layout may draw a panel in its glass/shadow window's stacking
        # position. That rendering relationship does not transfer event ownership.
        # Live Xcode's _NSAlertPanel owns its buttons; redirecting its clicks to
        # _NSGlassEffectWindow sends them to an unrelated background NSView.
        origin=self.windows[window].get('origin')
        if origin is None:raise ValueError(f'Mouse event for window {window} with no known position')
        pressed=event_type in (1,3,25)
        released=event_type in (2,4,26)
        dragged=event_type in (6,7,27)
        if event_type in (1,2,6):button=0
        elif event_type in (3,4,7):button=1
        key=(owner,button)
        # kCGMouseEventNumber identifies a button press and its matching release.
        # Motion is independent. A drag keeps the number and click count of its press.
        sequence=self.mouse_presses.get(key) if dragged or released else None
        if sequence is None:
            self.event_number+=1
            sequence=(self.event_number,click_state)
        if pressed:self.mouse_presses[key]=sequence
        elif released:self.mouse_presses.pop(key,None)
        if (pressed or released) and 0<=button<len(self.hid_buttons):
            self.hid_buttons[button]=int(pressed)
            if hasattr(self,'shared_state') and self.memory_alive(self.shared_state[1:]):
                hid_page=self.kernel.ports[self.shared_state[1]]['region']
                hid_page.write(self.HID_BUTTON_STATE_OFFSET+button,bytes((self.hid_buttons[button],)))
        number,click_state=sequence
        # 60 is read from the same record slot as 0 (+138, ldrsh in the encoder).
        mouse={0:number,60:number,1:click_state,2:255 if pressed or dragged else 0,3:button,91:window,92:window}
        point=(origin[0]+x,origin[1]+y)
        payload=self.encode_event_record(event_type,point,(x,y),guest_time.mach_ticks(),flags,window,owner,mouse)
        self.publish_pointer_position(point)
        self.queue_datagram(owner,0,payload)
        self.kernel.record(dict(kind='input',action='mouse',type=event_type,window=window,x=x,y=y,button=button,event_number=number))
        return number
    KEY_EVENT_TYPES=frozenset((10,11))
    @staticmethod
    def encode_key_record(event_type,time_ns,flags,window,connection,keycode,chars):
        """A key-down (10) or key-up (11) record in the token order and widths Apple's own encoder writes: real CGEventCreate +
        CGEventSetType + CGEventSetIntegerValueField(9) + CGEventKeyboardSetUnicodeString + CGEventCreateData in
        work/claude-3/cgevent/keyprobe.py run key-3 (bytes kept there). Common part as encode_event_record; then the keyboard
        block 9 (key code), 8, 10, 76, 77, 78, 79, 80, 81, 127, 128 (u32), then 82 = the characters, one u32 per UTF-16 unit,
        count = units (count 0 when none). Measured: setting a string made field 80 = 0x10; its meaning is not read, mirrored
        here only when characters are present. Location points are 0,0 as Apple's encoder wrote for this event."""
        def u32(ident,value):return struct.pack('>II',0x14000|ident,value&0xffffffff)
        def u64(ident,value):return struct.pack('>IQ',0x10000|ident,value&0xffffffffffffffff)
        def point(ident):return struct.pack('>Iff',0x2C000|ident,0.0,0.0)
        units=list(struct.unpack(f'<{len(chars.encode("utf-16-le"))//2}H',chars.encode('utf-16-le'))) if chars else []
        if len(units)>0xfff:raise ValueError('Key event string too long for one token')
        out=struct.pack('>I',2)+u32(53,0)+u32(54,0)+u32(55,event_type)+point(56)+point(57)+u64(58,time_ns)
        out+=u32(59,flags)+u32(51,window)+u32(52,connection)+u32(106,0)+u32(107,0)
        values={9:keycode,80:0x10 if units else 0}
        for ident in (9,8,10,76,77,78,79,80,81,127,128):out+=u32(ident,values.get(ident,0))
        out+=struct.pack('>I',(len(units)<<16)|0x4000|82)+b''.join(struct.pack('>I',u) for u in units)
        return out
    def post_key_event(self,owner,event_type,keycode,chars,window,flags=0):
        """A real key event for connection `owner` (event datagram type 0, as mouse events). Only called when a viewer
        sends a key the user pressed: this server never invents input. Key code: Mac kVK_* value; chars: the typed text."""
        if event_type not in self.KEY_EVENT_TYPES:raise ValueError(f'Key event type {event_type} is not a key type')
        if window not in self.windows:raise ValueError(f'Key event for unknown window {window}')
        # A host-provided printable character sets the CGEvent Unicode override.
        # With that override AppKit misses Command key equivalents (verified
        # with Command-U and Command-1). Let the guest derive the character
        # from the key code and modifiers in both phases of an ASCII chord.
        # F1 through F20 also represent key equivalents, with a private-use
        # character generated by the translator, never typed host text.
        if len(chars) == 1 and ((flags & 0x100000 and ' ' <= chars <= '~')
                                or (flags & 0x800000 and '\uf704' <= chars <= '\uf717')):
            chars = ''
        self.queue_datagram(owner,0,self.encode_key_record(event_type,guest_time.mach_ticks(),flags,window,owner,keycode,chars))
        # Keep typed text in the event only, out of long-lived guest reports.
        self.kernel.record(dict(kind='input',action='key',type=event_type,window=window,
                                owner=owner,keycode=keycode,flags=flags,has_text=bool(chars)))
    SCROLL_WHEEL_EVENT_TYPE=22
    @staticmethod
    def scroll_fields(delta,unit):
        """Scroll fields for a one-axis (vertical) wheel event, as real CGEventCreateScrollWheelEvent2(NULL, unit, 1, delta, 0, 0)
        sets them: work/claude-3/cgevent/wheelprobe2.py run sweep-1 (bytes in runs/wheelprobe2-sweep-1.out).
          line (kCGScrollEventUnitLine), n:  11 = n, 93 = n in 16.16 fixed point, 96 = 10*n, 88 = 0  (n -100..1000 measured, linear)
          pixel (kCGScrollEventUnitPixel), p: 11 = sign(p), 93 = p/10 in 16.16 truncated, 96 = p, 88 = 1  (only |p| <= 10 measured)
        Field names are the public CGEventField numbers (11 delta axis 1, 88 is continuous, 93 fixed-point delta axis 1, 96 point delta axis 1).
        A pixel delta beyond what was measured stops by name rather than guess Apple's rounding of field 11."""
        if unit=='line':return {11:delta,93:delta*65536,96:delta*10,88:0}
        if unit=='pixel':
            if abs(delta)>10:raise ValueError(f'Pixel scroll delta {delta}: Apple\'s field-11 rounding was measured only for |delta| <= 10')
            return {11:(delta>0)-(delta<0),93:int(delta*65536/10),96:delta,88:1}
        raise ValueError(f'Scroll unit {unit!r} is not line or pixel')
    @staticmethod
    def encode_scroll_record(time_ns,flags,window,connection,location,window_location,fields):
        """A scroll-wheel record (type 22) in the token order and widths Apple's own encoder writes, MATCHED BYTE FOR BYTE in the test
        against real CGEventCreateScrollWheelEvent2 + CGEventSetLocation + CGEventCreateData (wheelprobe.py wheel-1, wheelprobe2.py sweep-1).
        Common part as encode_event_record; then the scroll block 11, 12, 13, 88, 137, 93, 94, 95, 96, 97, 98, 173, 99, 100 (u32) and
        175, 176, 177, 178 (one f32 each). `fields` maps ids to values; absent ids are 0. Apple's fresh event has window location (-1,-1)."""
        def u32(ident,value):return struct.pack('>II',0x14000|ident,value&0xffffffff)
        def u64(ident,value):return struct.pack('>IQ',0x10000|ident,value&0xffffffffffffffff)
        def point(ident,p):return struct.pack('>Iff',0x2C000|ident,float(p[0]),float(p[1]))
        out=struct.pack('>I',2)+u32(53,0)+u32(54,0)+u32(55,22)+point(56,location)+point(57,window_location)+u64(58,time_ns)
        out+=u32(59,flags)+u32(51,window)+u32(52,connection)+u32(106,0)+u32(107,0)
        for ident in (11,12,13,88,137,93,94,95,96,97,98,173,99,100):out+=u32(ident,fields.get(ident,0))
        for ident in (175,176,177,178):out+=struct.pack('>If',0x1C000|ident,float(fields.get(ident,0)))
        return out
    def post_scroll_event(self,owner,window,x,y,delta,unit='line',flags=0):
        """A real vertical scroll-wheel event for connection `owner` (event datagram type 0, as mouse and key events) at window-relative
        point (x, y), top-left origin. delta: lines (default) or pixels, positive up as in CoreGraphics. Only called when a viewer sends a
        wheel turn the user made: this server never invents input. Locations as post_mouse_event (window location filled in: inferred,
        as for mouse events; Apple's encoder alone leaves it -1,-1). No phases or momentum: a plain wheel notch, as CGEventCreateScrollWheelEvent2 makes."""
        if window not in self.windows:raise ValueError(f'Scroll event for unknown window {window}')
        origin=self.windows[window].get('origin')
        if origin is None:raise ValueError(f'Scroll event for window {window} with no known position')
        fields=self.scroll_fields(delta,unit)
        import time as _time
        point=(origin[0]+x,origin[1]+y)
        payload=self.encode_scroll_record(guest_time.mach_ticks(),flags,window,owner,point,(x,y),fields)
        self.publish_pointer_position(point)
        self.queue_datagram(owner,0,payload)
        self.kernel.record(dict(kind='input',action='scroll',window=window,x=x,y=y,delta=delta,unit=unit))
    @staticmethod
    def region_bounds(region):
        """Bounds of a CGRegion as sent in transactions: u32 tokens, bands of (y, n, n-2 x values), starting with the
        -inf band (0x80000000) and ending with 0x7fffffff (layout seen in SetWindowShape; e.g. 1x28 =
        80000000 2 | 0 4 0 1 | 28 2 | 7fffffff). Returns (x, y, width, height) or None for an empty region."""
        words=struct.unpack(f'<{len(region)//4}i',region[:len(region)//4*4]);i=0;xs=[];ys=[]
        while i+1<len(words) and words[i]!=0x7fffffff:
            y,n=words[i],words[i+1];band=words[i+2:i+n]
            if y!=-0x80000000:ys.append(y)
            if band:xs.extend(band)
            i+=n
        if not xs or len(ys)<2:return None
        return (min(xs),min(ys),max(xs)-min(xs),max(ys)-min(ys))
    @staticmethod
    def tagged_number(value):
        """SkyLight's tagged number encoding (0x18273a224 integers; 0x48 f32 / 0x88 f64 when not integral)."""
        if isinstance(value,float) and not value.is_integer():return bytes((0x88,))+struct.pack('<d',value)
        value=int(value)
        raw=value.to_bytes(8,'big',signed=True)
        pad=0xff if value<0 else 0
        stripped=raw.lstrip(bytes((pad,)))
        return bytes(((len(stripped)<<4)|(1 if value<0 else 0),))+stripped
    def window_query(self,message):
        """30474 SLSWindowQueryRun (client stub 0x182b14c40, real server 0x182b520d8): see outputs/claude-3/window-query-notes.md.
        Request: NDR, u64 argument, u32 length, query (tagged): leading count of explicit window ids (0 = predicate path),
        Owner, WorkspaceWindowListOptions, SpaceListOptions, 4 tag ints, two arrays. Reply 30574: complex, OOL (empty
        here), NDR, u32 inline count, inline result (padded), u32 OOL size. Result: u32 offsets [windows, spaces,
        displays] (-1 absent); window section = u32 count + u32 entry offsets; entry = the stream the client decoder
        0x182b16f40 reads (order read in full). INFERENCES, labelled, to be corrected by the next stop:
        - which windows match: the real filter 0x1827acc08 tests server window-state bits not modelled here; this server
          lists every ordered window (options 0x2a2 disable the owner filter, read), i.e. window 1 once ordered;
        - level 0 (normal), alpha 1, no parent, all four rects = the window's bounds (scale 1), +284 = 0, attribute bytes 0;
        - spaces and displays sections absent; the window's own space list = [desktop 1] as u64 ids;
        - tags = the last SetWindowTags with flag 1 (flag read as set/clear: inferred);
        - entry offsets point at the WindowID integer (the server writes a 1 byte before each entry; inferred to be skipped)."""
        body=message['body']
        if len(body)<20 or message['descriptors']:raise ValueError('Malformed WindowServer window query')
        argument,length=struct.unpack_from('<QI',body,8)
        if length>4096 or len(body)<20+length:raise ValueError('Malformed WindowServer window query')
        from arm64_skylight_transaction import Reader
        reader=Reader(body[20:20+length])
        explicit=reader.number()
        if explicit:raise ValueError(f'Window query with {explicit} explicit window ids is not implemented')
        owner,options,space_options=reader.number(),reader.number(),reader.number()
        tags=[reader.number() for _ in range(4)]
        arrays=[reader.number(),reader.number()]
        if any(tags) or any(arrays):raise ValueError(f'Window query with tags {tags} or arrays {arrays} is not implemented')
        self.kernel.record(dict(kind='window',action='query',owner=owner,options=hex(options),space_options=hex(space_options)))
        blob=bytearray(struct.pack('<3i',0,-1,-1))
        offsets=[]
        for ident,window in sorted(self.windows.items()):
            if not window.get('ordered'):continue
            bounds=self.region_bounds(window.get('regions',{}).get('SetWindowShape',b''))
            # r97 (2026-11-19): New Project ordered window 8 before its shape/origin arrived, and raising here stopped the whole run.
            # INFERENCE: a window with no geometry yet is not listed (as if not yet on screen); it is recorded so the gap stays visible.
            if bounds is None or window.get('origin') is None:
                self.kernel.record(dict(kind='window',action='query-skip-unsized',window=ident));continue
            x,y=window['origin'];rect=(x,y,bounds[2],bounds[3])
            connection=next((n for n,c in self.connections.items() if window['endpoint'] in c['endpoints']),0)
            psn,app=next(iter(getattr(self,'applications',{}).items()),((0,0),dict(pid=0)))
            updates=[u for u in window.get('tag_updates',[]) if u[2]==1]
            tag_low,tag_high=(updates[-1][0],updates[-1][1]) if updates else (0,0)
            entry=bytearray()
            for value in (ident,connection,0,app['pid'],psn[0],psn[1],0,1):entry+=self.tagged_number(value)
            for _ in range(4):
                for value in rect:entry+=self.tagged_number(value)
            radius=window.get('corner_radius',0)
            for value in (radius,radius,window.get('corner_mask_corners',0),tag_low,tag_high):entry+=self.tagged_number(value)
            entry+=bytes(1)  # no constraints set
            spaces_offset=len(blob)+1+len(entry)+4+4+4+3
            entry+=struct.pack('<iii',0,spaces_offset,-1)+bytes(3)
            blob+=bytes((1,));offsets.append(len(blob));blob+=entry
            blob+=struct.pack('<IQ',1,1)  # this window's spaces: [desktop 1]
        struct.pack_into('<i',blob,0,len(blob))
        blob+=struct.pack(f'<I{len(offsets)}I',len(offsets),*offsets)
        if len(blob)>4096:raise ValueError('Window query result over 4096 bytes needs the OOL form')
        reply=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(blob))+bytes(blob)+bytes(-len(blob)%4)+struct.pack('<I',0)
        return dict(id=30574,body=reply,descriptors=[dict(kind='ool',data=b'')])
    # sls_transaction_commit_ca (SkyLight 0x18274a2c4, its first 24 bytes as read from the 27.2 cache). Real AppKit commits a window change that goes with a
    # CA commit here (-[NSWindow orderOut:] on What's New after Continue, sheets: see AddWindowToWindowOrderingGroup). It asks
    # SLSTransactionGetFencingContext (0x18274a5d8: the connection's CAContext at +0x68) and, on a real Mac, hands the stream to that context
    # with -setPayload: (0x18274a3fc), so the real WindowServer, also the CA render server, gets it with the CA commit. This process has no
    # CARenderServer, the context is nil, and the stream is dropped (SLSLogBreak, "commit with no context", 0x18274a40c); only the
    # completion port is registered (30568, "transaction completion pending"). Measured 2026-12-07, xcode-wintest-1207-000925: Continue on
    # What's New sent no order-out and the window stayed on screen. So the stream is read at entry (read only: tx+0x10 connection, +0x14
    # transaction ID, +0x20 bytes, +0x28 length; no END, see apply_ca_transaction) and applied at its 30568,
    # as the real server applies the payload with the commit that carries it.
    CA_COMMIT_ENTRY=0x18274a2c4
    CA_COMMIT_PROLOGUE=bytes.fromhex('7f2303d5ffc302d1fa6706a9f85f07a9f65708a9f44f09a9')
    def watch_ca_transactions(self):
        if getattr(self,'ca_transaction_hook',None) is not None:return
        machine=getattr(self.kernel,'machine',None);reader=getattr(self.kernel,'read',None)
        if machine is None or reader is None:return
        try:code=bytes(reader(self.CA_COMMIT_ENTRY,len(self.CA_COMMIT_PROLOGUE))) # The kernel's reader pages the cache in.
        except Exception:self.ca_transaction_hook=False;return # No SkyLight here (a test machine): nothing to watch.
        if code!=self.CA_COMMIT_PROLOGUE:
            self.ca_transaction_hook=False;self.kernel.record(dict(kind='window',action='ca transaction watch not installed: SkyLight differs'));return
        from unicorn import UC_HOOK_CODE
        from unicorn.arm64_const import UC_ARM64_REG_X0
        self.ca_transactions={}
        def entered(uc,address,size,user):
            try:
                tx=uc.reg_read(UC_ARM64_REG_X0)
                connection,transaction=struct.unpack('<II',bytes(uc.mem_read(tx+0x10,8)))
                data,length=struct.unpack('<QQ',bytes(uc.mem_read(tx+0x20,16)))
                if not data or not 0<length<=1<<20 or connection not in self.connections:return
                self.ca_transactions[(self.connections[connection]['endpoints'][0],transaction)]=bytes(uc.mem_read(data,length))
            except Exception as problem:self.ca_transaction_errors=getattr(self,'ca_transaction_errors',[])[-15:]+[repr(problem)] # Never disturb the guest from a hook.
        self.ca_transaction_hook=machine.hook_add(UC_HOOK_CODE,entered,begin=self.CA_COMMIT_ENTRY,end=self.CA_COMMIT_ENTRY)
        if not getattr(machine,'macrun_shared_backend',False):
            machine.ctl_flush_tb() # Unicorn hooks miss previously translated code.
    def apply_ca_transaction(self,local,transaction):
        """The stream sls_transaction_commit_ca dropped (see CA_COMMIT_ENTRY), applied as 30429 applies one. None if there is none."""
        payload=getattr(self,'ca_transactions',{}).pop((local,transaction),None)
        if payload is None or (local,transaction) in getattr(self,'applied_transactions',set()):return None
        from arm64_skylight_transaction import decode as decode_transaction
        try:
            # Measured 2026-12-07 (six streams): at this entry the stream has no END. SLSTransactionCommit appends it (0x182749cf4) only on the
            # 30429/30430 path; the server reading a payload knows its length. So END is added here; a stream that already ends cleanly is kept.
            try:operations=decode_transaction(payload+b'\xff')
            except ValueError:
                if not payload.endswith(b'\xff'):raise
                operations=decode_transaction(payload)
        except ValueError as problem:
            # Before this was read the stream was dropped and the run went on; one this decoder cannot read stays dropped, by name.
            self.kernel.record(dict(kind='window',action='CA commit payload not applied',transaction=transaction,error=str(problem)))
            folder=os.environ.get('LUMENWING_LIVE_DIR');self.unread_ca_payloads=getattr(self,'unread_ca_payloads',0)+1
            if folder and self.unread_ca_payloads<=64: # Its bytes, kept for reading the missing layout.
                with open(os.path.join(folder,'ca-payload-unread.jsonl'),'a') as stream:stream.write(json.dumps(dict(transaction=transaction,error=str(problem),stream=payload.hex()))+'\n')
            return None
        for name,fields in operations:self.apply_transaction_operation(name,fields)
        self.applied_transactions=getattr(self,'applied_transactions',set());self.applied_transactions.add((local,transaction))
        self.kernel.record(dict(kind='window',action='transaction',via='CA commit payload',transaction=transaction,operations=[name for name,_ in operations]))
        return operations
    def signal_transaction_complete(self,port,transaction,audit=None):
        """One message to a client's transaction completion port (see 30568), queued the way this kernel queues its own
        notifications (arm64_ipc no-senders path): bits 0, no reply, the server endpoint's audit token as on its replies."""
        from arm64_ipc import Message
        target=self.kernel.ports.get(port)
        if target is None or target.get('kind')=='dead':
            self.kernel.record(dict(kind='window',action='transaction complete, port gone',transaction=transaction));return
        self.kernel._enqueue(port,Message(0,port,0,0,30668,b'',destination_type=17,sender_audit=audit or self.kernel._audit()))
        self.kernel.record(dict(kind='window',action='transaction complete signalled',transaction=transaction,port=port))
    def _set_window_ordered(self,ident,ordered,order,how,**extra):
        """Visibility: the real occlusion routine (around SkyLight 0x182940cd0) posts 912 "window became visible" with
        the u32 window number when the window's visibility turns on; AppKit's only path to occlusionState Visible is
        that notification (callback 0x18a524660, registered at 0x18a4ecbcc). Inferred, labelled: on this server's one
        display and one desktop, with no other window covering it, an ordered-in window is visible at once.
        (The real routine also gates on window flag bit 11 at +2408, server state not modelled here.)"""
        target=self.windows[ident]
        # The stacking list, bottom to top, as the order requests place each window: 'front' (or above window 0) on top, 'above'/'below'
        # a named window next to it, below window 0 at the bottom. Levels are applied on top of this by publish_layout.
        stack=self.__dict__.setdefault('stack',[])
        if ident in stack:stack.remove(ident)
        if ordered:
            how_,relative=(order if isinstance(order,tuple) else ('above',0))
            if relative in stack and relative!=ident:
                at=stack.index(relative);stack.insert(at+1 if how_=='above' else at,ident)
            elif how_=='below':stack.insert(0,ident)
            else:stack.append(ident)
        if ordered:
            target['ordered']=True;target['order']=order
            self.desktop_members.add(ident)
            self.kernel.record(dict(kind='window',action='ordered',id=ident,how=how,origin=target.get('origin'),**extra))
        else:
            target['ordered']=False;self.desktop_members.discard(ident)
            self.kernel.record(dict(kind='window',action='ordered-out',id=ident,how=how,**extra))
        if bool(target.get('visible'))!=ordered:
            target['visible']=ordered
            owner=next((n for n,c in self.connections.items() if target['endpoint'] in c['endpoints']),None)
            if owner is not None:self.post_connection_notification(owner,912 if ordered else 913,struct.pack('<I',ident))
            self.update_unobscured()
        self.publish_layout()
    def publish_layout(self):
        """The screen as this server holds it, for a compositor: <LUMENWING_CA_CAPTURE_DIR>/windows.json, rewritten whenever it changes.
        Every ordered window with a layer context, a shape and an origin, bottom to top: sorted by level (SetWindowLevel; menus and popups
        sit above documents), then sublevel, then the stacking list. Coordinates are the display's, top-left origin, in points."""
        folder=os.environ.get('LUMENWING_CA_CAPTURE_DIR')
        if not folder:return
        stack=list(self.__dict__.get('stack',[]))
        # A menu (measured 2026-12-07, New Project's SwiftUI menu): AppKit orders the window it draws as glass and shadow (9, 75 points
        # larger all round) above its content window (8, the items, 54 KB of layers in its own context), and places 9 from 8 with
        # SetWindowOriginRelativeToWindow, but sends no order for 8, so the items never showed. Alerts and sheets are built the same way.
        # INFERRED, drawn only (AppKit is told nothing, so no visibility notice): such a content window is drawn in its own frame, in the
        # glass window's place in the stack, instead of the glass window (whose shadow margin would draw as an opaque box on a tile).
        # Input keeps the published content window's identity and coordinates;
        # the separate glass window supplies its stacking position only.
        carried={}
        for ident in stack:
            window=self.windows.get(ident) or {}
            order=window.get('order')
            if window.get('ordered') and isinstance(order,(tuple,list)) and order[0]=='above':
                below=self.windows.get(order[1])
                link=(below or {}).get('state',{}).get('SetWindowOriginRelativeToWindow') or {}
                if below and not below.get('ordered') and link.get('relative')==ident:carried[ident]=order[1]
        self.carried_by={content:glass for glass,content in carried.items()}
        rows=[]
        for position,ident in enumerate(stack):
            window=self.windows.get(ident)
            if not window or not window.get('ordered'):continue
            drawn=self.windows[carried[ident]] if ident in carried else window
            if drawn.get('layer_context') is None or drawn.get('origin') is None:continue
            bounds=self.region_bounds(drawn.get('regions',{}).get('SetWindowShape',b''))
            if bounds is None:continue
            rows.append(dict(window=carried.get(ident,ident),context=drawn['layer_context'],x=drawn['origin'][0],y=drawn['origin'][1],
                             width=bounds[2],height=bounds[3],level=window.get('level',0),sublevel=window.get('sublevel',0),stack=position))
        rows.sort(key=lambda row:(row['level'],row['sublevel'],row['stack']))
        text=json.dumps(dict(version=1,display=dict(width=self.DISPLAY['width'],height=self.DISPLAY['height']),windows=rows))
        if text==self.__dict__.get('_layout_text'):return
        self._layout_text=text
        path=os.path.join(folder,'windows.json');temporary=path+'.tmp'
        os.makedirs(folder,exist_ok=True)
        with open(temporary,'w') as f:f.write(text)
        os.replace(temporary,path)
    def apply_transaction_operation(self,name,fields):
        try:return self._apply_transaction_operation(name,fields)
        finally:
            self.place_relative_windows()
            self.publish_layout() # origin, shape, level and order all change through transactions
    def place_relative_windows(self):
        """SetWindowOriginRelativeToWindow {window, relative, x, y}: the `relative` window sits at `window`'s origin plus (x, y), and moves
        with it. INFERRED from geometry, measured 2026-12-07 on the SwiftUI menu under Xcode's New Project button: window 8 (152x141, the
        menu's content rect, placed just under the button by its own move) sent {8, 9, -75, -75}, and window 9 (302x291, ordered, the menu
        as drawn) is window 8's size plus 75 points on every side, with its event shape starting at (75, 75). Window 9 gets no move of
        its own, so without this it had no origin, stayed out of the layout, and the menu never showed."""
        # Links chain (measured: Welcome 1 places the menu's content window 8 at +(285, 286), and 8 places the drawn menu 9 at -75), so
        # repeat until nothing moves; a cycle stops after one pass per window.
        for _ in range(len(self.windows)):
            moved=False
            for ident,window in self.windows.items():
                link=(window.get('state') or {}).get('SetWindowOriginRelativeToWindow')
                if not link or window.get('origin') is None or link['relative'] not in self.windows:continue
                placed=(window['origin'][0]+link['x'],window['origin'][1]+link['y'])
                other=self.windows[link['relative']]
                if other.get('origin')!=placed:
                    other['origin']=placed;moved=True
                    self.kernel.record(dict(kind='window',action='placed relative to window',id=link['relative'],to=ident,origin=placed))
            if not moved:break
    def _apply_transaction_operation(self,name,fields):
        if name=='SetMenuBars':
            # Kept as sent, one per commit, and not drawn: a menu bar is the server's to draw, so these bytes are not pixels yet. Their layout is not read.
            self.menu_bars=dict(fields);self.kernel.record(dict(kind='window',action='set-menu-bars',option=fields['option'],flags=list(fields['flags']),size=len(fields['menu_bars']),data=fields['menu_bars'][:256].hex()));return
        """Carry out one decoded transaction operation on this server's window state, or stop by name. State-only operations
        are kept as given; nothing here draws. Inferences are labelled where they are made."""
        from arm64_skylight_transaction import STATE_NAMES,GLOBAL_NAMES
        if name in GLOBAL_NAMES: # One desktop, so nothing to switch or resize: inferred. Recorded only.
            self.kernel.record(dict(kind='window',action='global transaction',name=name,fields=dict(fields)));return
        ident=fields.get('window')
        if ident not in self.windows:raise ValueError(f'Transaction {name} for unknown window {ident}')
        if name in STATE_NAMES: # Real AppKit sends these. Kept as sent, on the window; nothing acts on them yet, so alpha, surfaces and groups change nothing drawn.
            self.windows[ident].setdefault('state',{})[name]=dict(fields);self.kernel.record(dict(kind='window',action='state',name=name,id=ident));return
        window=self.windows[ident]
        if name in self.REGION_OPERATIONS:
            window.setdefault('regions',{})[name]=fields['region']
        elif name=='SetWindowTags':
            # The trailing byte is the 5th argument; 0 then 1 in the captured commit (inferred: clear, then set). Kept raw.
            window.setdefault('tag_updates',[]).append((fields['tags_low'],fields['tags_high'],fields['flag']))
        elif name=='MoveWindowOnMatchingDisplayChangedSeed':
            # Moves only when the client's seed matches the server's (the operation's name and its seed argument).
            if fields['seed']==self.DISPLAY_CHANGED_SEED:window['origin']=(fields['x'],fields['y'])
        elif name=='SetWindowShadowProperties':window['shadow']=dict(fields['properties'])
        elif name=='SetWindowResolution':window['resolution']=fields['resolution']
        elif name=='SetWindowBoundsPath':window['bounds_path']=fields['path']
        elif name=='SetWindowCornerMask':window['corner_mask']=dict(fields)
        elif name=='ClearWindowCornerRadii':window.pop('corner_radius',None)
        elif name=='SetWindowCornerRadius':window['corner_radius']=fields['radius']
        elif name=='SetWindowCornerRadiusMaskedCorners':window['corner_mask_corners']=fields['corners']
        elif name=='OrderWindowGroupFrontConditionally':
            # Inferred, labelled: the condition is that the PSN passed (the caller's own, from _SLPSGetCurrentProcess) is
            # the front process. This server hosts exactly one application, registered by 30283; with no other
            # application it is the front process, so the window group is ordered front. A second application stops.
            applications=getattr(self,'applications',{})
            if fields['psn'] not in applications:raise ValueError(f"Conditional order front for unregistered process {fields['psn']}")
            # Several applications (measured 2026-11-29: real SimulatorTrampoline, an AppKit service, beside Xcode). INFERENCE, the front-process rule:
            # the first application to register stays the front process (nothing here makes another one front), so another application's
            # conditional order front does nothing, as a background process's would. Recorded, not ordered.
            front=getattr(self,'front_psn',None) or next(iter(applications))
            if fields['psn']!=front:
                self.kernel.record(dict(kind='windowserver',action='conditional order front skipped: not the front process',window=ident,psn=fields['psn'],front=front))
                return
            for member in list(window.get('ordering_group') or (ident,)):
                order='front' if member==ident or not self.windows[member].get('ordered') else self.windows[member]['order']
                self._set_window_ordered(member,True,order,'group front conditionally')
        elif name in ('OrderWindow','OrderWindowGroup','SafeOrderWindowGroup'):
            # Read ahead of real Xcode's modal license window, which the test client's path does not show. Inferred, as for the conditional form: with one display, one desktop and nothing covering
            # it, ordered in is visible at once. Order among several windows is kept as given, not computed; nothing draws from it yet.
            # Group ordering (PKGTransactionOrderWindowGroup 0x182a58654 -> 0x182938284): propagates across kCGSWindowOrderingGroup when place != 0, and skips group members when place == 0 (0x1829383e8).
            if fields['place']:
                order=('above' if fields['place']>0 else 'below',fields['relative'])
                members=list(window.get('ordering_group') or (ident,)) if name!='OrderWindow' else [ident]
                for member in members:
                    member_order=order if member==ident or not self.windows[member].get('ordered') else self.windows[member]['order']
                    self._set_window_ordered(member,True,member_order,name,place=fields['place'],relative=fields['relative'])
            else:
                self._set_window_ordered(ident,False,None,name)
        elif name=='AddWindowToWindowOrderingGroup':
            # PKGTransactionAddWindowToWindowOrderingGroup 0x182a5f1f8 -> CGXAddWindowToWindowOrderingGroup 0x182939998:
            # links `window` relative to `group` in a shared kCGSWindowOrderingGroup list (0x1e226b2d0).
            # Real AppKit orders a sheet in via _SLSTransactionCommitUsingMethod(..., 3/4) -> sls_transaction_commit_ca (0x18274a2c4),
            # which drops the commit with "SLSTransaction commit with no context" while +[CAContext remoteContext] has no CARenderServer,
            # and in parallel links the sheet to its ordered parent with AddWindowToWindowOrderingGroup (measured on r73 window 10 and
            # r89 window 12 NSLocalSavePanel). Inferred, labelled: joining an already-ordered target window's ordering group orders the
            # attached window in relative to that target on this single desktop.
            target=fields['group'];place=fields['place']
            if target not in self.windows:raise ValueError(f'Transaction {name} for unknown group window {target}')
            if not place or ident==target:raise ValueError(f'Transaction {name} with place={place} window={ident} group={target} is not implemented')
            g_win=window.get('ordering_group');g_target=self.windows[target].get('ordering_group')
            if g_win is not None and g_target is not None and g_win is not g_target:
                raise ValueError(f'Transaction {name} between distinct ordering groups is not implemented')
            group=g_target if g_target is not None else g_win
            if group is None:
                group=[ident,target] if place<0 else [target,ident]
            else:
                if ident in group:group.remove(ident)
                if target not in group:group.append(target)
                idx=group.index(target)
                group.insert(idx if place<0 else idx+1,ident)
            for member in group:self.windows[member]['ordering_group']=group
            self.kernel.record(dict(kind='window',action='ordering-group-add',id=ident,place=place,group=target,members=list(group)))
            if self.windows[target].get('ordered') and not window.get('ordered'):
                self._set_window_ordered(ident,True,('above' if place>0 else 'below',target),name,place=place,group=target)
        elif name=='RemoveWindowFromWindowOrderingGroup':
            # PKGTransactionRemoveWindowFromWindowOrderingGroup 0x182a5f30c -> CGXRemoveWindowFromWindowOrderingGroup 0x182939ea0.
            group=window.pop('ordering_group',None)
            if group is not None:
                if ident in group:group.remove(ident)
                if len(group)<=1:
                    for member in list(group):self.windows.get(member,{}).pop('ordering_group',None)
                    group.clear()
            self.kernel.record(dict(kind='window',action='ordering-group-remove',id=ident))
        elif name=='ClearWindowOrderingGroup':
            # PKGTransactionClearWindowOrderingGroup 0x182a5f3bc -> CGXClearWindowOrderingGroup 0x182939654.
            group=window.pop('ordering_group',None)
            if group is not None:
                for member in list(group):self.windows.get(member,{}).pop('ordering_group',None)
                group.clear()
            self.kernel.record(dict(kind='window',action='ordering-group-clear',id=ident))
        elif name in ('SetWindowLevel','SetWindowSubLevel'):window['level' if name=='SetWindowLevel' else 'sublevel']=fields['level']
        else:raise ValueError(f'Transaction operation {name} is not implemented')
    def record_notification_port_state(self):
        """Measurement only: for each port a notification was posted to, record (when it changes) how many messages
        wait there and which port sets hold it, so a trace shows whether the client dequeued the notification."""
        ports=getattr(self,'notification_ports',set());last=getattr(self,'notification_port_state',{})
        ipc=getattr(self.kernel,'ipc_ports',None);table=getattr(self.kernel,'ports',{})
        if not ports or ipc is None:return
        for port in sorted(ports):
            queue=ipc.get(port,{}).get('queue',())
            indexed=getattr(self.kernel,'port_sets',None)
            candidates=((n,table.get(n)) for n in indexed(port)) if indexed is not None else table.items()
            sets=sorted(hex(n) for n,p in candidates if isinstance(p,dict) and p.get('kind')=='portset' and port in p.get('members',()))
            state=(len(queue),tuple(sets))
            if last.get(port)!=state:
                last[port]=state;self.notification_port_state=last
                self.kernel.record(dict(kind='notification-port',port=hex(port),queued=len(queue),portsets=sets))
    def handle(self,message):
        record=dict(kind='windowserver',id=message['id'],body=message['body'].hex(),descriptors=message['descriptors'])
        self.kernel.record(record)
        self.record_notification_port_state()
        if message['id']==29004:
            # _SLWindowServerCreateServerPort (SkyLight 0x1829a1070) calls this stub, 0x18269a088, and wraps the result with CFMachPortCreateWithPort. Real server
            # routine 0x182b1e734: header-only request; reply 29104, complex, 40 bytes, one port descriptor, disposition 20 (constant at 0x182c2c7f0).
            # Inferred: the server-global port it makes the right from is this endpoint, as in 29000; HIToolbox probably watches it for server death.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer server-port request')
            return dict(id=29104,body=b'',descriptors=[dict(name=message['local'],disposition=20)])
        if message['id']==29014:
            # _XGetConsoleDevices (server routine 0x182b1f450), asked by _SLSCopyDevicesDictionary (block 0x1826f1db0) under
            # SLSDefaultKeyboardID <- SLEventSourceCreate <- the default event source of SLEventCreateFromData (measured in
            # cgevent probe cg-1). Request: header only. Reply 29114, complex, 68 bytes, 2 descriptors (client checks
            # 0x1826f1ebc..f18): a send right (received as 17) to the server's console-devices port, which the real server
            # constructs once and keeps (global +3932); then OOL bytes of its devices data, NDR, u32 size == OOL size.
            # The client parses those bytes with the same parser as 30456 (0x1826f3914 -> 0x182699fc0, must be a dictionary),
            # so this server sends the same devices dictionary 30456 sends. INFERRED, labelled: the real server sends size 0
            # when it holds no devices data; consistency with 30456 was chosen instead. Nothing has ever been sent to the
            # port; a message to it stops by name.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer console-devices request')
            if not getattr(self,'console_devices_port',None):self.console_devices_port=self.new_service(self.console_devices_message)
            devices=plistlib.dumps(dict(getattr(self,'devices',{})),fmt=plistlib.FMT_BINARY)
            return dict(id=29114,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(devices)),
                        descriptors=[dict(name=self.console_devices_port,disposition=20),dict(kind='ool',data=devices)])
        if message['id']==30578:
            # _SLSSetFrontProcessWithInfo (client SkyLight 0x182899c5c..d84; real server stub 0x182b59ecc). Complex, 72 bytes: one out-of-line property list of activation info, NDR, PSN
            # high and low, two u32s, u32 size equal to the descriptor's (the stub checks it). Reply 30678, 36 bytes, NDR and RetCode. Real caller: AppKit activating for the open-app Apple Event.
            # Inferred: with one application the request simply succeeds and it is front. The real routine goes on to policy and notifications not read; none is sent here.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=28 or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':raise ValueError('Malformed WindowServer set-front-process request')
            high,low,first,second,size=struct.unpack_from('<IIIII',body,8)
            data=bytes(descriptors[0]['data'])
            if size!=len(data):raise ValueError('WindowServer set-front-process size differs from its descriptor')
            if (high,low) not in getattr(self,'applications',{}):raise ValueError(f'WindowServer set-front-process for unregistered process {(high,low)}')
            changed=getattr(self,'front_process',{}).get('psn')!=(high,low)
            self.front_process=dict(psn=(high,low),first=first,second=second,info=plistlib.loads(data))
            self.kernel.record(dict(kind='window',action='front process',psn=[high,low],first=first,second=second,changed=changed))
            # The front application LaunchServices answers is this one: _NXIsActiveApp reads it, not this server. An ASN's high and low words are the PSN's (_LSASNExtractHighAndLowParts in GetFrontProcess).
            launchservices=getattr(getattr(self.kernel,'launchd',None),'launchservices',None)
            if changed and launchservices is not None:launchservices.bring_forward((high<<32)|low)
            # Real SetFrontProcessInternal (0x1826b73b4) tells the new front process with an event of type 20, which is how AppKit learns it is active. With one application there is
            # no old front process to tell (type 19). Inferred: the shorts are 0 and the other PSN is 0 when none was front; the sources of the shorts in the real routine are not read.
            # Its other calls, ReleaseAllKeyFocus and SendNotificationToEveryConnectionOfPSN, are not modelled.
            owner=next((n for n,c in self.connections.items() if self.applications[(high,low)].get('endpoint') in c['endpoints'] or self.applications[(high,low)].get('endpoint')==n),None)
            if changed and owner is None and len(self.connections)==1:owner=next(iter(self.connections))
            if changed and owner is not None:
                import time as _time
                self.queue_datagram(owner,0,self.encode_process_event(20,guest_time.monotonic_ns()))
                self.kernel.record(dict(kind='input',action='activated',psn=[high,low]))
            return dict(id=30678,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==30139:
            # SLSGetKeyFocusProcess. Real _XGetKeyFocusProcess 0x182b3a1bc: header-only request, reply 30239. With a key-focus thief it answers the thief's process and byte +44 = 0; with none, the front process and +44 = 1. No process: RetCode -600, 36 bytes.
            # Here no connection steals key focus, so it is always the front process.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer key-focus-process request')
            front=getattr(self,'front_process',None)
            if front is None:return dict(id=30239,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',-600),descriptors=[])
            return dict(id=30239,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iIIB3x',0,*front['psn'],1),descriptors=[])
        if message['id'] in (30128,30129):
            # SLSSetRegisteredCursor 0x1827f21bc: 30129 asks whether a named cursor is registered, and 30128 sets it. Both: NDR, offset, length (at most 128, with its NUL), name padded to 4. Real _XIsCursorRegistered 0x182b39940 and _XSetRegisteredCursor 0x182b39874.
            # 30129: reply 30229, 40 bytes, NDR, RetCode 0, byte registered. 30128: one-way from this client, sets the connection's cursor; an unknown name is dropped there as RetCode 1007, which this client never reads. No cursor is shown here.
            # Inferred: real WindowServer holds its system cursors from the start (SLSCursorNameForSystemCursor names them com.apple.coregraphics.*). Any other name is unregistered, so AppKit will go on to register it and that request stops by name.
            body=message['body']
            if len(body)<17 or message['descriptors']:raise ValueError('Malformed WindowServer cursor request')
            length=struct.unpack_from('<I',body,12)[0]
            if not 1<=length<=128 or len(body)!=16+((length+3)&~3) or body[16+length-1]!=0 or 0 in body[16:16+length-1]:raise ValueError('Malformed WindowServer cursor name')
            name=body[16:16+length-1].decode('utf-8');registered=name.startswith('com.apple.coregraphics.')
            if message['id']==30129:return dict(id=30229,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,registered),descriptors=[])
            if registered:self.connection_cursor=name
            self.kernel.record(dict(kind='window',action='set cursor',name=name,registered=registered))
            return None
        if message['id']==32063:
            # SLSGetWindowServerTimebase. Real _XGetWindowServerTimebase 0x182b2acec: header-only request, calls mach_timebase_info, reply 32163, 44 bytes: NDR, RetCode 0, numer, denom.
            # Real convert_time 0x182763f9c asks it to convert an event's time, so a real event reaches this. Server and client share this kernel's
            # clock, so the answer is trap -89's: guest_clock.TIMEBASE (125/3, a 24 MHz counter as on Apple silicon).
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer timebase request')
            return dict(id=32163,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iII',0,*guest_time.TIMEBASE),descriptors=[])
        if message['id']==29010:
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer server-port request')
            if not hasattr(self,'session_port'):self.session_port=self.new_service(self.handle)
            # The real 27.2 stub expects a 40-byte complex reply containing
            # one send right, with no NDR or scalar return code.
            return dict(id=29110,body=b'',descriptors=[dict(name=self.session_port,disposition=20)])
        if message['id']==29000:
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer protocol query')
            # Reply with this server's actual endpoint and the protocol version
            # required by the 27.2 client (600.0). No server redirection occurs.
            # Inferred: the trailing boolean describes a redirected server;
            # false is used, and the client does not consult it for this endpoint.
            return dict(id=29100,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<IIB3x',600,0,0),descriptors=[dict(name=message['local'],disposition=20)])
        if message['id']==32000:
            # SLSNewConnection handshake, outputs/codex/skylight-map.md: request has two send rights, NDR, offset, nameCount, name.
            # Reply 32100 is complex, 64 bytes: two send rights, NDR, then a u32 connection ID (read by SkyLight into connection+16).
            # Inferred: the order and roles of the two returned rights, and that any nonzero ID is acceptable.
            if len(message['descriptors'])!=2 or len(message['body'])<16:raise ValueError('Malformed WindowServer connection request')
            count=struct.unpack_from('<I',message['body'],12)[0]
            client=message['body'][16:16+count].split(b'\0')[0].decode('utf8','replace')
            connection=len(self.connections)+1
            # Measured at SLSNewConnection 0x1829c7d94: the client maps the SECOND right with mach_vm_map(size 64, ANYWHERE,
            # offset 0, copy FALSE, cur/max VM_PROT_READ), keeps the address at connection+96, then deallocates the right.
            # So it is a read-only shared memory object, not a service. Its 64-byte layout is not yet known: a new server
            # leaves it zero (inferred). The first right receives the connection's requests (30378 arrives on it).
            endpoints=(self.new_service(self.handle),self.new_memory(64,'connection shared state',1))
            self.connections[connection]=dict(name=client,endpoints=endpoints,rights=message['descriptors'])
            self.watch_ca_transactions()
            return dict(id=32100,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',connection),descriptors=[dict(name=name,disposition=20) for name in endpoints])
        if message['id']==32006:
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer shared-state request')
            if not hasattr(self,'shared_state') or not self.memory_alive(self.shared_state):
                # The client maps the scoreboard and HID event source at
                # 0x18297ba58 and 0x18292f780. AppKit calls SLSInputButtonState
                # (0x1826f0864), which reads one byte per button from the HID
                # mapping. The real CGXUpdateScoreboard writes 0 on release
                # (0x18274bd80) and 1 on press (0x18274bdb4).
                # Replacing a single expired port must not strand the other
                # page in a reader that still has it mapped.
                state,hid=getattr(self,'shared_state',(None,None))
                if not self.memory_alive((state,)):state=self.new_memory(1040,'server state')
                if not self.memory_alive((hid,)):hid=self.new_memory(968,'server state extension')
                self.shared_state=(state,hid)
                self.publish_pointer_position(self.cursor_position)
                hid_page=self.kernel.ports[self.shared_state[1]]['region']
                hid_page.write(self.HID_BUTTON_STATE_OFFSET,self.hid_buttons)
            return dict(id=32106,body=b'',descriptors=[dict(name=name,disposition=20) for name in self.shared_state])
        if message['id']==34006:
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer state-table request')
            if not hasattr(self,'state_tables') or not self.memory_alive(self.state_tables):
                # Client mappings at0x182833154/1a4/1f8 establish these exact
                # sizes and protections. Inferred table schema: an initially
                # empty server has zero generations/counts and no entries.
                self.state_tables=(self.new_memory(40,'state-table control',3),self.new_memory(13824,'state table'),self.new_memory(13856,'state-table extension'))
            return dict(id=34106,body=b'',descriptors=[dict(name=name,disposition=20) for name in self.state_tables])
        if message['id']==34005:
            # SkyLight displayAccelerator (0x182832ad8), called by
            # SLSDisplayCopyCurrentMetalDevice. Success carries a port and an
            # accelerator ID. This display has no Darwin accelerator service.
            # The client maps a simple failure reply to kCGErrorFailure (1000).
            if len(message['body'])!=16 or message['descriptors']:
                raise ValueError('Malformed WindowServer display accelerator query')
            return dict(id=34105,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1000),descriptors=[])
        if message['id']==34003:
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer state snapshot query')
            # "GetDisplaySystemState" (SkyLight 0x18282918c; reply 34103 OOL). Header read at 0x1828295b4..65c: u32, u64,
            # u32, u32, u32 (stored !=0), u32, u32, u8 optional-UUID byte, then a u32 display count and the display records
            # (wire format in display_record). Header fields other than the count are not named yet: sent as 0.
            displays=self.display_records()
            snapshot=struct.pack('<IQ5IBI',0,0,0,0,0,0,0,0,len(displays))+b''.join(displays)
            return dict(id=34103,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(snapshot)),descriptors=[dict(kind='ool',data=snapshot)])
        if message['id']==30378:
            # Stub at SkyLight 0x1826969fc, read in full: request is NDR, u32 selector, u32 count (<=1024), count u32 values.
            # Its only accepted reply is simple, 36 bytes, id 30478: NDR then a return code, which the stub returns.
            # Caller 0x182695d48 (inside SLSNewConnection) sends selector 0 and a list built from its connection object,
            # ignores the result except 1010, which sets a flag byte at object+104. Inferred, not proven: the list names
            # notification types the connection wants. They are recorded per endpoint; nothing is posted until real events exist.
            body=message['body']
            if len(body)<16 or message['descriptors']:raise ValueError('Malformed WindowServer 30378 request')
            selector,count=struct.unpack_from('<II',body,8)
            if count>1024 or len(body)!=16+4*count:raise ValueError('Malformed WindowServer 30378 request')
            values=struct.unpack_from(f'<{count}I',body,16)
            # Selector 0: initial/reconnect registration (0x182695da4, 0x1828b285c). Selector 2: sent by _SLSPostBroadcast-
            # Notification's path after the client erases a type from its vector (0x1828b2800..838, 0x1828b28a4). Both send
            # the complete current list, so the endpoint's registration is replaced by it.
            if selector not in (0,2):raise ValueError(f'WindowServer 30378 selector {selector} is not understood; values={values}')
            owner=next((n for n,c in self.connections.items() if message['local'] in c['endpoints']),None)
            self.requested_notifications=getattr(self,'requested_notifications',{})
            self.requested_notifications[(owner,message['local'])]=set(values)
            self.update_unobscured()
            return dict(id=30478,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==30379:
            # Stub sending at SkyLight 0x1826973a4 (mach_msg), reached from _SLSRegisterConnectionNotifyProc:
            # request NDR, u32 count (<=1024), count u32 notification types; reply 30479 simple, 36 bytes, NDR + return code.
            # This confirms 30378's list as notification types. The types are added to the endpoint's registration.
            body=message['body']
            if len(body)<12 or message['descriptors']:raise ValueError('Malformed WindowServer 30379 request')
            count=struct.unpack_from('<I',body,8)[0]
            if count>1024 or len(body)!=12+4*count:raise ValueError('Malformed WindowServer 30379 request')
            owner=next((n for n,c in self.connections.items() if message['local'] in c['endpoints']),None)
            self.requested_notifications=getattr(self,'requested_notifications',{})
            self.requested_notifications.setdefault((owner,message['local']),set()).update(struct.unpack_from(f'<{count}I',body,12))
            self.update_unobscured()
            return dict(id=30479,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==29016:
            # _SLSCopySessionPropertiesTemporaryBridge (SkyLight 0x1828f0e10), reached from HIServices _RegisterApplication.
            # Request: NDR, then the caller dictionary's "asid", "auid", "cgsid" integers (keys read at 0x1828f0e8c..f14).
            # Reply 29116: complex, 56 bytes, one OOL descriptor (type 1) whose size equals the trailing u32 after NDR;
            # SkyLight decodes it with CFPropertyListCreateWithData and requires a CFDictionary (0x182699fc0/0x18269847c).
            # HIServices then reads kCGSSessionIDKey and kCGSSessionOnConsoleKey (GOT 0x1e0165520/538 -> CoreGraphics keys).
            body=message['body']
            if len(body)!=20 or message['descriptors']:raise ValueError('Malformed WindowServer session-properties request')
            asid,auid,cgsid=struct.unpack_from('<III',body,8)
            session=self.kernel.audit_session
            if asid!=session['asid'] or auid!=session['auid']:
                raise ValueError(f'WindowServer session query for audit session {asid}/uid {auid}, which this server does not host')
            # This server hosts exactly one session, the console session of the kernel's audit session. Its CGS session
            # number is this server's own assignment (257, the number macOS gives its first console session; not measured here).
            if cgsid not in (0,257):raise ValueError(f'WindowServer session query for unknown CGS session {cgsid}')
            properties=plistlib.dumps({'kCGSSessionIDKey':257,'kCGSSessionAuditIDKey':asid,'kCGSSessionUserIDKey':auid,
                                       'kCGSSessionOnConsoleKey':True},fmt=plistlib.FMT_BINARY)
            return dict(id=29116,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(properties)),descriptors=[dict(kind='ool',data=properties)])
        if message['id']==30272:
            # _SLSPackagesEnableConnectionWindowModificationNotifications(cid, enable, bool *out) at SkyLight 0x182b0693c:
            # request NDR + enable byte (3 pad); reply 30372 simple, 40 bytes: NDR, return code, out byte.
            # The measured caller (CoreFoundation 0x18471f1dc) checks only the return code. Inferred: the out byte is the
            # previous enable state; it is reported as such from this server's own per-endpoint record.
            body=message['body']
            if len(body)!=12 or message['descriptors'] or body[9:12]!=b'\0\0\0':raise ValueError('Malformed WindowServer 30272 request')
            self.window_modification_notifications=getattr(self,'window_modification_notifications',{})
            previous=self.window_modification_notifications.get(message['local'],False)
            self.window_modification_notifications[message['local']]=bool(body[8])
            return dict(id=30372,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,int(previous)),descriptors=[])
        if message['id']==30270:
            # _SLSPackagesEnableConnectionOcclusionNotifications(cid, enable, bool *out) at SkyLight 0x182b06584: the same
            # layout as 30272 (enable byte at body+8, 3 pad; reply 30370 simple, 40 bytes: NDR, rc, out byte). Called by
            # CoreFoundation 0x18471f24c, which checks only the return code. Out byte = previous state (inferred, as 30272).
            body=message['body']
            if len(body)!=12 or message['descriptors'] or body[9:12]!=b'\0\0\0':raise ValueError('Malformed WindowServer 30270 request')
            self.occlusion_notifications=getattr(self,'occlusion_notifications',{})
            previous=self.occlusion_notifications.get(message['local'],False)
            self.occlusion_notifications[message['local']]=bool(body[8])
            return dict(id=30370,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,int(previous)),descriptors=[])
        if message['id']==30283:
            # "CreateApplication" (log tag at SkyLight 0x182697718), stub 0x1826975ec, from _SLPSRegisterWithServer.
            # Request: NDR, PSN (u32 high, u32 low), u32 a, u32 b, u32 c, u32 pid, u32 0, u32 nameCount (<=128), name
            # padded to 4, byte flag + 3 pad, u32 d, u32 16. Reply 30383 simple, 36 bytes: NDR + return code.
            # The server records the process; meanings of a..d are not known and are recorded as sent.
            body=message['body']
            if len(body)<56 or message['descriptors']:raise ValueError('Malformed WindowServer CreateApplication request')
            high,low,a,b,c,pid,zero,count=struct.unpack_from('<8I',body,8)
            padded=(count+3)&~3
            if count>128 or zero or len(body)!=52+padded:raise ValueError('Malformed WindowServer CreateApplication request')
            name=body[40:40+count].split(b'\0')[0].decode('utf8','replace')
            flag,d,tail=struct.unpack_from('<B3xII',body,40+padded)
            # The sender's pid from its message's audit trailer. Was this task's own, which held only while Xcode was the one client; measured
            # 2026-11-29: real SimulatorTrampoline (a child task, an NSApplication service) registers with this WindowServer too.
            audit=message.get('sender_audit') or b''
            audit_pid=struct.unpack('<8I',audit)[5] if len(audit)==32 else struct.unpack('<8I',self.kernel._audit())[5] if hasattr(self.kernel,'_audit') else pid
            if tail!=16 or pid!=audit_pid:raise ValueError(f'WindowServer CreateApplication differs from the measured shape: pid {pid}, tail {tail}')
            self.applications=getattr(self,'applications',{})
            self.applications[(high,low)]=dict(name=name,pid=pid,fields=(a,b,c,flag,d),endpoint=message['local'])
            return dict(id=30383,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==30119:
            # "SetNotifications", stub SkyLight 0x1826979d4, from _SLPSModifyConnectionNotifications(cid, set, clear, out)
            # (0x18289a7ec): request NDR, PSN (u32 high, u32 low), u32 set mask, u32 clear mask; reply 30219 simple,
            # 40 bytes: NDR, return code, u32 written to out. AppKit (0x18a3c8a48) passes out=NULL. The server keeps a mask
            # per PSN; out is the resulting mask (inferred: no measured caller reads it).
            body=message['body']
            if len(body)!=24 or message['descriptors']:raise ValueError('Malformed WindowServer SetNotifications request')
            high,low,set_mask,clear_mask=struct.unpack_from('<4I',body,8)
            self.process_notifications=getattr(self,'process_notifications',{})
            mask=(self.process_notifications.get((high,low),0)&~clear_mask)|set_mask
            self.process_notifications[(high,low)]=mask
            return dict(id=30219,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iI',0,mask),descriptors=[])
        if message['id']==30574:
            # "GetSessionUID", _SLSGetSessionUID (stub SkyLight 0x18292b468..): empty request; reply 30674 simple, 40 bytes:
            # NDR, return code, u32 uid. The session this server hosts belongs to the kernel's audit-session user, the same
            # value 29016 reports as kCGSSessionUserIDKey.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer session-uid query')
            return dict(id=30674,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iI',0,self.kernel.audit_session['auid']),descriptors=[])
        if message['id']==30441:
            # "GetSystemUIHasRTLDirection", _SLSGetSystemUIHasRTLDirectionLegacy (stub SkyLight 0x182a28b9c..ca8): empty
            # request; reply 30541 simple, 40 bytes: NDR, return code, byte cached at a SkyLight global (+424).
            # This server's session has no UI language preference set, so its UI is the default left-to-right: 0
            # (inferred from that absence, not measured on a Mac).
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer RTL-direction query')
            return dict(id=30541,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,int(getattr(self,'ui_rtl',False))),descriptors=[])
        if message['id']==32003:
            # GetDebugOptions, real SkyLight stub0x182698698..824: empty request;
            # reply32103 is simple40bytes: NDR, return code, u32 options at+36.
            # The window creation path caches these options before proceeding
            # (0x1829a5f78..88). This server has no debug options enabled.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer debug-options query')
            return dict(id=32103,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iI',0,getattr(self,'debug_options',0)),descriptors=[])
        if message['id']==30263:
            # NewWindow, captured from real AppKit (client-codex-c4). The first
            # actual shape is empty, not a guessed CGRect. CoreGraphics shape
            # validator0x181ef4328 recognizes these sentinel/length words.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=32 or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':
                raise ValueError('Malformed WindowServer NewWindow request')
            backing,length,flags,context,client_word=struct.unpack_from('<IIIQI',body,8)
            shape=descriptors[0]['data']
            if length!=len(shape):raise ValueError('NewWindow region length differs from its descriptor')
            if shape!=struct.pack('<3I',0x80000000,2,0x7fffffff):
                raise ValueError(f'NewWindow region layout not implemented: {shape.hex()}')
            # The first scalar is the window ID: result+48 -> byref atSP+352
            # via the SECOND pointer saved at stubSP+8 (0x1829961c8..1dc/364).
            # Constructor x1 then object+16 (0x182996684). Confirmed by the
            # immediate30611 caller, which sends this ID before construction.
            ident=max(self.windows,default=0)+1
            shared=self.new_memory(176,f'window {ident} shared state',1)
            self.windows[ident]=dict(id=ident,endpoint=message['local'],shape=shape,backing=backing,flags=flags,
                                     context=context,client_word=client_word,shared=shared,ordered=False,surface=None)
            # Constructor0x182996574..5a4 maps the right for176B read-only.
            # Inferred initial state: an empty newly created window has no
            # state changes/geometry yet. Unnamed scalar outputs (object+36,
            # +40,+132 and an unused captured word) are initially zero; no GPU
            # resource or pixel buffer is claimed by this response.
            self.kernel.record(dict(kind='window',action='create',id=ident,backing=backing,flags=flags,empty=True))
            return dict(id=30363,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<5I',ident,0,0,0,0),
                        descriptors=[dict(name=shared,disposition=20)])
        if message['id']==30611:
            # SLSSetWindowClientPerceivedType0x1829a9950..acc, tag at0x1829a9a18:
            # NDR + windowID + type; reply30711 simple36B NDR/rc. Called at
            # 0x1829a6700..714 immediately after NewWindow, before local construction.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer perceived-window-type request')
            ident,perceived=struct.unpack_from('<II',message['body'],8)
            if ident not in self.windows:raise ValueError(f'Client perceived type for unknown window{ident}')
            self.windows[ident]['perceived_type']=perceived
            return dict(id=30711,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==30025:
            # SLSSetWindowOpaqueShape -> block0x182997e1c..f24. Send-only
            # MACH_SEND_MSG,60B: OOL region + NDR/windowID/repeated region size.
            # Preserve the client's actual opaque region; it is not geometry
            # and does not itself supply pixels or order the window.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=16 or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':
                raise ValueError('Malformed WindowServer opaque-shape update')
            ident,length=struct.unpack_from('<II',body,8);shape=descriptors[0]['data']
            if length!=len(shape):raise ValueError('Opaque region length differs from its descriptor')
            if ident not in self.windows:raise ValueError(f'Opaque shape for unknown window{ident}')
            self.windows[ident]['opaque_shape']=shape
            return None
        if message['id']==30243:
            # SLSCreateLayerContext0x1829b6824..6a18: empty request, complex
            # reply30343,52B,one send right,NDR,u32 context ID. QuartzCore
            # 0x18e0d31f4..3208 stores ID at its context+4, port at+248, then
            # sends a real complex64B setup message to that port. It therefore
            # names a retained context service, not a memory object or GPU.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer layer-context creation')
            self.layer_contexts=getattr(self,'layer_contexts',{})
            ident=max(self.layer_contexts,default=0)+1;port=self.new_service(self.handle)
            self.layer_contexts[ident]=dict(id=ident,port=port,owner=message['local'])
            return dict(id=30343,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',ident),
                        descriptors=[dict(name=port,disposition=20)])
        if message['id']==30264:
            # SLSSetWindowLayerContext(cid, wid, context) 0x1829a68bc..9fc, measured in client-claude3-c9: one-way
            # (mach_msg option MACH_SEND_MSG only, 40 bytes, no reply port), body NDR, u32 window ID (window+16),
            # u32 from 0x188018560(context argument). Sent only when the window's state word (+128) is 5; on send
            # success SkyLight retains the context at window+72. Inferred, labelled: that u32 is the layer-context ID
            # this server issued in 30243 (the captured value is 1, the only context issued), so it is checked here.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer window layer-context request')
            ident,context=struct.unpack_from('<II',message['body'],8)
            if ident not in self.windows:raise ValueError(f'Layer context for unknown window {ident}')
            if context not in getattr(self,'layer_contexts',{}):raise ValueError(f'Window {ident} names unknown layer context {context}')
            self.windows[ident]['layer_context']=context;self.publish_layout()
            self.kernel.record(dict(kind='window',action='layer-context',id=ident,context=context))
            self.update_unobscured()
            return None
        if message['id']==30048:
            # SLSSetWindowProperty(cid, wid, key, value) 0x1829ac0a0..16c, measured in client-claude3-c10: one-way
            # (MACH_SEND_MSG only), complex 0x80000013, one OOL descriptor (the value serialized as a binary plist),
            # body NDR, u32 window ID, key as offset 0 / count / string (mig_strncpy, max 128, padded 4), u32 data count.
            # First caller: AppKit setting kCGSWindowTitle to "" (bplist00 'P', an empty ASCII string).
            body=message['body'];descriptors=message['descriptors']
            if len(body)<24 or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':raise ValueError('Malformed WindowServer window-property update')
            ident,offset,count=struct.unpack_from('<III',body,8)
            if offset or count>128 or len(body)!=20+((count+3)&~3)+4:raise ValueError('Malformed WindowServer window-property update')
            key=body[20:20+count].split(bytes(1))[0].decode('utf8','replace')
            data=descriptors[0]['data'];size=struct.unpack_from('<I',body,len(body)-4)[0]
            if size!=len(data):raise ValueError('Window property length differs from its descriptor')
            if ident not in self.windows:raise ValueError(f'Window property {key!r} for unknown window {ident}')
            try:value=plistlib.loads(bytes(data))
            except Exception as error:raise ValueError(f'Window property {key!r} is not a property list: {error}; data={bytes(data).hex()}')
            self.windows[ident].setdefault('properties',{})[key]=value
            self.kernel.record(dict(kind='window',action='property',id=ident,key=key,value=repr(value)[:200]))
            return None
        if message['id']==30051:
            # SLSSetWindowEventMask(cid, wid, mask) 0x1829b86cc..77c (via SLSSetEventMask), measured in client-claude3-c10:
            # one-way (MACH_SEND_MSG only, 40 bytes), body NDR, u32 window ID, u32 event mask; the client also keeps the
            # mask at window+236. Recorded per window; events are delivered only once this server has input to send.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer window event-mask update')
            ident,mask=struct.unpack_from('<II',message['body'],8)
            if ident not in self.windows:raise ValueError(f'Event mask for unknown window {ident}')
            self.windows[ident]['event_mask']=mask
            return None
        if message['id']==30325:
            # SLSCopySpacesForWindows(cid, mask, windows) 0x182970b08..c9c, measured in client-claude3-c15: request complex,
            # one OOL descriptor (u32 window IDs, size 4*count), NDR, u32 mask (captured 0x00040007), u32 count.
            # Reply 30425 checked at 0x182970c14..c68: complex, 56 bytes, one OOL descriptor of u64 space IDs, NDR, u32 count,
            # with size/8 == count; 0x18297a964 turns it into a CFArray of 64-bit numbers.
            # One ordinary desktop is this server's explicit policy. New windows
            # have no membership; actual ordering adds them. Only the measured
            # all/user-space masks are supported. Inference, scoped to this
            # single active and visible ordinary desktop: the two observed
            # high-bit selections0x30000/0x40000 yield the same membership.
            # Their full multi-space filtering rules remain unimplemented.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=16 or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':raise ValueError('Malformed WindowServer CopySpacesForWindows request')
            mask,count=struct.unpack_from('<II',body,8);data=bytes(descriptors[0]['data'])
            if count>4096 or len(data)!=4*count:raise ValueError('CopySpacesForWindows window list differs from its count')
            idents=struct.unpack(f'<{count}I',data)
            # 0x9: measured 2026-11-29 (real Xcode after New Project on its welcome window). Bit 0 selects the current space; bit 3 is
            # not read. INFERENCE: with one desktop that is current and visible, the membership is the same as for the masks above.
            if mask not in (0x30007,0x40007,0x9):raise ValueError(f'WindowServer request 30325 needs implementation for mask {mask:#x}')
            for ident in idents:
                if ident not in self.windows:raise ValueError(f'CopySpacesForWindows for unknown window {ident}')
            spaces=[self.desktop_space] if self.desktop_members.intersection(idents) else []
            self.kernel.record(dict(kind='window',action='copy-spaces',windows=list(idents),mask=mask,spaces=spaces))
            return dict(id=30425,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(spaces)),
                        descriptors=[dict(kind='ool',data=struct.pack(f'<{len(spaces)}Q',*spaces))])
        if message['id']==30565:
            # SLSGetSpaceNeedsSafeAperture0x18297a40c..6b0: NDR+u64
            # space ID, simple30665 reply40B, NDR+i32 status+u8 flag.
            # Native checks0x18297a61c..650. This virtual rectangular desktop
            # has no physical safe-aperture cutout. An unknown ID (captured0
            # before any window exists) gets kCGErrorIllegalArgument1001;
            # do not invent a space0 or alias it silently to the desktop.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed space safe-aperture query')
            space=struct.unpack_from('<Q',message['body'],8)[0]
            error=0 if space==self.desktop_space else 1001
            self.kernel.record(dict(kind='space',action='needs-safe-aperture',space=space,error=error,needs=False))
            return dict(id=30665,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',error,0),descriptors=[])
        if message['id']==30311:
            # SLSWindowIsOrderedIn0x1829a9190..268 calls MIG0x182698dc0:
            # request NDR+u32 window, reply30411 simple40B,NDR+i32 rc+
            # u8 ordered (checked0x182698ea4..edc). Query retained state;
            # neither this answer nor the query performs an ordering action.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed window ordered-in query')
            ident=struct.unpack_from('<I',message['body'],8)[0]
            if ident not in self.windows:raise ValueError(f'Ordered-in query for unknown window {ident}')
            ordered=self.windows[ident]['ordered']
            self.kernel.record(dict(kind='window',action='is-ordered-in',id=ident,ordered=ordered))
            return dict(id=30411,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,int(ordered)),descriptors=[])
        if message['id']==30181:
            # SLSSetConnectionProperty, one-way (mach_msg2 send only, measured in claude1-occl-13): NDR, u32 connection, u32 string offset 0,
            # u32 NUL-inclusive key count, padded UTF8 key, u32 size of the OOL binary property list. Kept for the server's own 30182 answers.
            body=message['body'];out_of_line=[d for d in message['descriptors'] if d.get('kind')=='ool']
            if len(body)<24 or len(out_of_line)!=1 or len(message['descriptors'])!=1 or message.get('remote'):raise ValueError('Malformed connection-property update')
            connection,offset,count=struct.unpack_from('<III',body,8);end=20+((count+3)&~3)
            if offset or not 0<count<=128 or len(body)!=end+4 or body[20+count-1]!=0:raise ValueError('Malformed connection-property key')
            data=bytes(out_of_line[0]['data'])
            if struct.unpack_from('<I',body,end)[0]!=len(data):raise ValueError('Connection-property size differs from its data')
            key=body[20:20+count-1].decode();value=plistlib.loads(data)
            self.set_connection_properties=getattr(self,'set_connection_properties',{});self.set_connection_properties[(connection,key)]=value
            self.kernel.record(dict(kind='windowserver-property',connection=connection,key=key,value=repr(value)[:80]))
            return None
        if message['id']==30182:
            # SLSCopyConnectionProperty0x1829ca258..4a0: NDR+u32
            # connection+u32 string offset(0)+u32 NUL-inclusive key count+
            # padded UTF8 key. Reply30282 complex56B, OOL binary property
            # list,NDR+u32 byte count (checks0x1829ca3d4..438). Actual AppKit
            #0x18a9f0ae0..b6c requires ConnectionDefaultSpace as CFNumber64.
            body=message['body']
            if len(body)<20 or message['descriptors']:raise ValueError('Malformed connection-property query')
            connection,offset,count=struct.unpack_from('<III',body,8)
            if offset or not 0<count<=128 or len(body)!=20+((count+3)&~3) or body[20+count-1]!=0:
                raise ValueError('Malformed connection-property key')
            if connection not in self.connections:raise ValueError(f'Property query for unknown connection {connection}')
            key=body[20:20+count-1].decode('utf8')
            stored=getattr(self,'set_connection_properties',{})
            # Real _XGetConnectionProperty 0x182b3d2e0 -> CGXCopyConnectionProperty -> get_connection_property: a lookup. A key it does not hold replies the same complex 56 bytes with an empty
            # out-of-line region. Inferred: the client's 0x1826a0218 turns size 0 into no value; not run.
            if key!='ConnectionDefaultSpace' and (connection,key) not in stored:
                self.kernel.record(dict(kind='connection',action='copy-property',connection=connection,key=key,value=None))
                return dict(id=30282,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',0),descriptors=[dict(kind='ool',data=b'')])
            value=self.desktop_space if key=='ConnectionDefaultSpace' else stored[(connection,key)];data=plistlib.dumps(value,fmt=plistlib.FMT_BINARY)
            self.kernel.record(dict(kind='connection',action='copy-property',connection=connection,key=key,value=value))
            return dict(id=30282,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(data)),descriptors=[dict(kind='ool',data=data)])
        if message['id']==30372:
            # SLSCopyManagedDisplayForSpace0x182975cc4..6030: request
            # NDR+u64 space. Reply30472 simple52B,NDR+rc+16B UUID;
            # success checks0x182975f28..44/601c..2c. The desktop belongs
            # to this server's sole display. Unknown IDs return a36B error.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed managed-display-for-space query')
            space=struct.unpack_from('<Q',message['body'],8)[0]
            if space!=self.desktop_space:
                return dict(id=30472,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1001),descriptors=[])
            self.kernel.record(dict(kind='space',action='managed-display',space=space,display=self.DISPLAY['id']))
            return dict(id=30472,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0)+self.DISPLAY['uuid'],descriptors=[])
        if message['id']==30445:
            # Structural/tracking-region ID reservation. Actual
            # SLSAddTrackingRegion0x1829ad640 ->0x18269e15c ->0x1829bab18
            # consumes IDs from connection+88's pool; when empty, it requests
            #1000 at0x1829babe4..c54. Request NDR+u64 count. Reply30545
            # simple44B,NDR+i32 rc+packed u64 first ID (checks0x1829baca4..ce8).
            # The native pool then hands out count consecutive IDs. Reserve
            # actual disjoint ranges here; this neither installs regions nor
            # synthesizes pointer events.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed tracking-region ID reservation')
            count=struct.unpack_from('<Q',message['body'],8)[0]
            if not 0<count<=1024*1024:raise ValueError('Tracking-region ID reservation exceeds implementation budget')
            first=getattr(self,'next_tracking_id',1)
            if first+count>=1<<64:raise ValueError('Tracking-region ID space exhausted')
            self.next_tracking_id=first+count
            self.tracking_reservations=getattr(self,'tracking_reservations',[])
            self.tracking_reservations.append((message['local'],first,count))
            self.kernel.record(dict(kind='tracking-region',action='reserve',first=first,count=count,connection=message['local']))
            return dict(id=30545,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iQ',0,first),descriptors=[])
        if message['id']==30393:
            # Native tracking-region installation0x1829bae2c..ee4, called
            # from SLSAddTrackingRegion through0x1829bab18. Send-only88B,
            # one OOL CGRegion. Body NDR+u32 kind+u32 window+u64 refcon+
            # u32 options+u32 bytecount+u8 native-space+3 pad+u64 regionID.
            # Retain geometry under an actually reserved ID. No input event
            # has occurred, and none is fabricated; input routing is separate.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=44 or message.get('remote') or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':
                raise ValueError('Malformed tracking-region installation')
            kind,window,refcon,options,count,native_space,ident=struct.unpack_from('<IIQIIB3xQ',body,8)
            shape=bytes(descriptors[0]['data'])
            if len(shape)!=count or count>1024*1024:raise ValueError('Tracking-region byte count differs from its descriptor')
            # Window 0: a region not tied to any window (measured 2026-11-29, real Xcode's welcome window -> New Project). Kept like the others under window 0; nothing routes input through it.
            if window and window not in self.windows:raise ValueError(f'Tracking region for unknown window {window}')
            # Real _XAddStructuralRegionOfType 0x182b4c864 takes the kind and these fields from the caller. This server only keeps them and routes no input through them, so any values are
            # kept as sent; real Xcode's views differ from the test client's (1,0,0,0). Native-space is the byte the client sends as a bool; more than that is not understood, so it stops.
            if native_space>1:raise ValueError(f'WindowServer request 30393 native-space byte {native_space} is not understood')
            if not any(owner==message['local'] and first<=ident<first+size for owner,first,size in getattr(self,'tracking_reservations',[])):
                raise ValueError(f'Tracking region {ident} was not reserved by this connection')
            regions=getattr(self,'tracking_regions',{})
            if ident in regions:raise ValueError(f'Tracking region {ident} is already installed')
            regions[ident]=dict(window=window,kind=kind,refcon=refcon,options=options,native_space=native_space,shape=shape)
            self.tracking_regions=regions
            self.kernel.record(dict(kind='tracking-region',action='install',id=ident,window=window,bytes=count))
            return None
        if message['id']==30399:
            # SLSStructuralRegionSetClippedByWindow0x1829adb00..bb4,
            # send-only44B,NDR+u64 regionID+u8 bool+3 zero padding.
            body=message['body']
            if len(body)!=20 or message.get('remote') or message['descriptors'] or body[16]>1 or any(body[17:]):
                raise ValueError('Malformed tracking-region clipping update')
            ident=struct.unpack_from('<Q',body,8)[0]
            region=getattr(self,'tracking_regions',{}).get(ident)
            if region is None:raise ValueError(f'Clipping update for unknown tracking region {ident}')
            if not any(owner==message['local'] and first<=ident<first+size for owner,first,size in getattr(self,'tracking_reservations',[])):
                raise ValueError('Tracking-region clipping update belongs to another connection')
            region['clipped_by_window']=bool(body[16])
            self.kernel.record(dict(kind='tracking-region',action='set-window-clipping',id=ident,clipped=region['clipped_by_window']))
            return None
        if message['id']==30395:
            # SLSStructuralRegionSetShape 0x1829ad760, block 0x1829ad800..8ac (r49, real Xcode, from AppKit 0x18aa7a994): one-way, 64 bytes, one OOL CGRegion; body NDR+u64 regionID+u32 bytecount.
            # The new shape replaces the kept one. Nothing routes through it or draws from it yet.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=20 or message.get('remote') or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':
                raise ValueError('Malformed tracking-region shape update')
            ident,count=struct.unpack_from('<QI',body,8);shape=bytes(descriptors[0]['data'])
            if len(shape)!=count or count>1024*1024:raise ValueError('Tracking-region byte count differs from its descriptor')
            region=getattr(self,'tracking_regions',{}).get(ident)
            if region is None:raise ValueError(f'Shape update for unknown tracking region {ident}')
            if not any(owner==message['local'] and first<=ident<first+size for owner,first,size in getattr(self,'tracking_reservations',[])):
                raise ValueError('Tracking-region shape update belongs to another connection')
            region['shape']=shape
            self.kernel.record(dict(kind='tracking-region',action='set-shape',id=ident,bytes=count))
            return None
        if message['id'] in (30394,30396,30397,30398,30400):
            # Read ahead of real Xcode, from their stubs; no run has sent these yet. All one-way, body NDR+u64 regionID, then: 30394 SLSRemoveStructuralRegion 0x1829ad6b8 nothing;
            # 30396 SLSStructuralRegionMove 0x1829ad8dc x,y as i64 (fcvtzs); 30397 SLSStructuralRegionSetLevel 0x1829ad9a0 u64; 30398 SLSStructuralRegionSetEventMask 0x1829ada50 u32.
            # Kept on the region. Nothing routes through or draws from them yet.
            form,fields={30394:('',()),30396:('<qq',('x','y')),30397:('<Q',('level',)),30398:('<I',('event_mask',)),30400:('<6f',('child_a','child_b','child_c','child_d','child_tx','child_ty'))}[message['id']] # 30400 SLSStructuralRegionSetChildRegionTransform 0x1829adbb8: six doubles at a pointer, sent as f32 (fcvtn). Names inferred: an affine transform.
            body=message['body']
            if len(body)!=16+(struct.calcsize(form) if form else 0) or message.get('remote') or message['descriptors']:raise ValueError(f"Malformed tracking-region update {message['id']}")
            ident=struct.unpack_from('<Q',body,8)[0]
            region=getattr(self,'tracking_regions',{}).get(ident)
            if region is None:raise ValueError(f"Request {message['id']} for unknown tracking region {ident}")
            if not any(owner==message['local'] and first<=ident<first+size for owner,first,size in getattr(self,'tracking_reservations',[])):
                raise ValueError(f"Tracking-region request {message['id']} belongs to another connection")
            if message['id']==30394:del self.tracking_regions[ident]
            else:region.update(zip(fields,struct.unpack_from(form,body,16)))
            self.kernel.record(dict(kind='tracking-region',action=f"request {message['id']}",id=ident))
            return None
        if message['id']==30225:
            # SLSSetWindowEventShape 0x1829ac664, block 0x1829ac700..7b4 (Xcode's toolbar popover):
            # MACH_SEND_MSG only, 60 bytes including one OOL descriptor. NDR, window ID, region byte count.
            # Use the same window-region state as the transaction form, preserving the complete CGRegion.
            body=message['body'];descriptors=message['descriptors']
            if (len(body)!=16 or body[:8]!=bytes((0,0,0,0,1,0,0,0)) or message.get('remote')
                    or len(descriptors)!=1 or descriptors[0].get('kind')!='ool'):
                raise ValueError('Malformed WindowServer window-event-shape update')
            ident,count=struct.unpack_from('<II',body,8);region=bytes(descriptors[0]['data'])
            if count!=len(region) or count>1024*1024:
                raise ValueError('Window event-shape byte count differs from its descriptor')
            self.apply_transaction_operation('SetWindowEventShape',dict(window=ident,region=region))
            self.kernel.record(dict(kind='window',action='set-event-shape',id=ident,bytes=count))
            return None
        if message['id']==30226:
            # SLSSetKeyTranslationTableFromPtr 0x1829cb34c, block 0x1829cb4a8 (r52, real HIToolbox _ISSendWindowServerKeyboardLayoutUpdate): one-way, 56 bytes, one OOL block; body NDR + u32 size. Real __XSetKeyTranslationTable 0x182b3fdbc.
            # The layout bytes are kept as sent. Nothing translates keys through them here yet.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=12 or message.get('remote') or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':raise ValueError('Malformed WindowServer key-translation-table update')
            size=struct.unpack_from('<I',body,8)[0];data=bytes(descriptors[0]['data'])
            if len(data)!=size or size>16*1024*1024:raise ValueError('Key translation table size differs from its descriptor')
            self.key_translation_table=data
            self.kernel.record(dict(kind='window',action='key-translation-table',bytes=size))
            return None
        if message['id']==30562:
            # SLSGetLastUsedKeyboardID 0x1826f21c4 (r52, real AppKit's menu shortcut updater): no arguments. Reply 30662, 40 bytes, NDR, rc, id. Real __XGetLastUsedKeyboardID 0x182b58484 returns what the server last saw.
            # No keyboard has been used on this server, so 0; on 0 the real client takes SLSDefaultKeyboardID itself (0x1826f22d0, 0x1826f2324).
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer last-used-keyboard request')
            return dict(id=30662,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<ii',0,0),descriptors=[])
        if message['id']==30013:
            # SLSGetWindowLevel 0x1829a7e1c -> 0x1826993d4 (r49, real -[NSWindow _setModal:]): request NDR + u32 window. Reply 30113 per that stub and real __XGetWindowLevel 0x182b32da0: 40 bytes, NDR, rc, level;
            # an unknown window is the 36-byte form with rc 1000. The level is what SetWindowLevel last set. Inferred, labelled: a window never given one is at the normal level, 0.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer window-level query')
            window=self.windows.get(struct.unpack_from('<I',message['body'],8)[0])
            if window is None:return dict(id=30113,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1000),descriptors=[])
            return dict(id=30113,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<ii',0,window.get('level',0)),descriptors=[])
        if message['id']==30370:
            # SLSCopyBestManagedDisplayForRect(cid, rect) 0x182975788..9ec, measured in client-claude3-c15: request NDR,
            # CGRect as x, y, width, height (f64; a null rect is sent as 0,0,inf,inf). Reply 30470 checked at
            # 0x182975904..9e8: simple, 52 bytes, NDR, return code, 16 bytes that 0x1829755dc turns into the display's
            # UUID object (cached against the display-changed seed). First caller asked about (0, 800, 1, 28).
            # This server presents exactly one display. Inferred, labelled: whatever rule picks the best display (overlap,
            # nearest, main), with one display it is that display. More displays would need the rule, so they stop.
            if len(message['body'])!=40 or message['descriptors']:raise ValueError('Malformed WindowServer best-display request')
            rect=struct.unpack_from('<4d',message['body'],8)
            # One display by construction (DISPLAY is a single constant); adding displays must add the selection rule here.
            self.kernel.record(dict(kind='display',action='best-for-rect',rect=rect,display=self.DISPLAY['id']))
            return dict(id=30470,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0)+self.DISPLAY['uuid'],descriptors=[])
        if message['id']==30373:
            # SLSManagedDisplayCurrentSpaceAllowsWindow(cid, display UUID, wid) 0x1829773xx..590, measured in
            # client-claude3-c15: request NDR, 16-byte display UUID, u32 window ID. Reply 30473 checked at
            # 0x1829774c4..58c: simple, 40 bytes, NDR, return code, u8 at +36; the function returns rc==0 && byte.
            # Inferred, labelled: this server has no fullscreen or other special spaces, so a display's current space is
            # an ordinary desktop, which allows an ordinary window: 1. Unknown display or window stops.
            if len(message['body'])!=28 or message['descriptors']:raise ValueError('Malformed WindowServer space-allows-window request')
            uuid=message['body'][8:24];ident=struct.unpack_from('<I',message['body'],24)[0]
            if uuid!=self.DISPLAY['uuid']:raise ValueError(f'Space query for unknown display {uuid.hex()}')
            if ident not in self.windows:raise ValueError(f'Space query for unknown window {ident}')
            return dict(id=30473,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,1),descriptors=[])
        if message['id']==30036:
            # Sent by SLSDisableUpdateToken (0x18285c38c -> stub 0x18269be1c..78), measured in client-claude3-c15: one-way
            # (MACH_SEND_MSG only), 24-byte header, no body. The connection asks the server to hold screen updates until it
            # re-enables them. Counted per endpoint; this server shows nothing on screen yet, so there is nothing to hold.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer disable-update request')
            self.updates_disabled=getattr(self,'updates_disabled',{})
            self.updates_disabled[message['local']]=self.updates_disabled.get(message['local'],0)+1
            return None
        if message['id'] in (30429,30430):
            # 30429 "TransactionCommitAsync" (stub 0x182b2f68c..7e8, real Xcode, -[NSWindow _doOrderWindow:], r49): one-way, same body as the sync form, up to 16384 inline. Real
            # _XTransactionCommitAsync 0x182b4fc40 passes the same fields to the same PKGTransactionCommit. Applied here on receipt, an order the client cannot tell from a real server's later one (inferred).
            # "TransactionCommitSync" (SkyLight stub 0x182b2f7f0..9e4), measured in client-claude3-c15: request complex,
            # one OOL descriptor, NDR, u32 transaction ID (tx+20, as SLSTransactionGetTransactionID reads), u64 tx+24
            # (unnamed), u32 inline count (<=4096), inline bytes padded to 4, u32 OOL size. The stream is inline when small,
            # otherwise out of line (0x182749e3c..). Reply 30530 checked at 0x182b2f964..9a8: simple, 36 bytes, NDR + rc.
            # Every operation is decoded (arm64_skylight_transaction, strict) and applied before the reply; any operation
            # this server cannot carry out stops, so success is never sent for work that was not done.
            from arm64_skylight_transaction import decode as decode_transaction
            body=message['body'];descriptors=message['descriptors'];one_way=message['id']==30429
            if len(body)<28 or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':raise ValueError('Malformed WindowServer transaction commit')
            if one_way and message.get('remote'):raise ValueError('One-way WindowServer transaction commit carries a reply port')
            transaction,field,count=struct.unpack_from('<IQI',body,8)
            if count>(16384 if one_way else 4096) or len(body)!=24+((count+3)&~3)+4:raise ValueError('Malformed WindowServer transaction commit')
            ool_size=struct.unpack_from('<I',body,len(body)-4)[0];ool=bytes(descriptors[0]['data'])
            if count and ool_size:raise ValueError('Transaction commit with both inline and out-of-line streams is not implemented')
            stream=body[24:24+count] if count else ool[:ool_size]
            if not count and len(ool)<ool_size:raise ValueError('Transaction commit OOL stream shorter than stated')
            operations=decode_transaction(stream)
            for name,fields in operations:self.apply_transaction_operation(name,fields)
            self.applied_transactions=getattr(self,'applied_transactions',set());self.applied_transactions.add((message['local'],transaction))
            pending=getattr(self,'transaction_ports',{}).get((message['local'],transaction))
            if pending is not None and not pending.get('signalled'):
                self.signal_transaction_complete(pending['port'],transaction,self.kernel.ports.get(message['local'],{}).get('audit'))
                pending['signalled']=True
            self.kernel.record(dict(kind='window',action='transaction',transaction=transaction,field=field,
                                    operations=[name for name,_ in operations]))
            if one_way:return None
            return dict(id=30530,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==30568:
            # Sent by SLSTransactionCommit after the commit returns (0x182749f44..a110), measured in codex-draw-1: one-way
            # (MACH_SEND_MSG only), complex, 56 bytes: one port descriptor (a receive right the client constructed at
            # 0x182749fe0 and watches with a dispatch MACH_RECV source), NDR, u32 transaction ID (tx+20), u32 (0 here).
            # What the client does with that port (0x18274a748, run by the dispatch source or by SLSTransactionWait): one
            # mach_msg receive, MACH_RCV_TIMEOUT 500 ms, 52-byte buffer. Any message completes the transaction: the id
            # and contents are not read, the message is destroyed, completion handlers run. A timeout logs
            # "SLSTransaction decode timed out". So the server sends one message there once the transaction is done.
            # Registration can also precede application: the real
            # SLSTransactionCommitUsingMethod path calls the registration helper
            # at0x18274a518..524 without a30430 send (codex-draw-2 transaction2).
            # Retain that port as pending; never invent application/completion.
            # The message is a bare 24-byte header; its id (30668, request + 100) is this server's choice, unread by SkyLight.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=16 or len(descriptors)!=1 or descriptors[0].get('kind')!='port':raise ValueError('Malformed WindowServer transaction completion-port registration')
            transaction,extra=struct.unpack_from('<II',body,8)
            port=descriptors[0]['name']
            self.transaction_ports=getattr(self,'transaction_ports',{})
            self.transaction_ports[(message['local'],transaction)]=dict(port=port,extra=extra)
            self.apply_ca_transaction(message['local'],transaction)
            if (message['local'],transaction) not in getattr(self,'applied_transactions',set()):
                self.kernel.record(dict(kind='window',action='transaction completion pending',transaction=transaction))
                return None
            self.signal_transaction_complete(port,transaction,self.kernel.ports.get(message['local'],{}).get('audit'))
            self.transaction_ports[(message['local'],transaction)]['signalled']=True
            return None
        if message['id'] in (40002,40003):
            # CoreAnimation render commit to a layer-context port (issued in 30243), measured in codex-draw-1: one-way
            # (bits 0x1100, no reply port), sent from QuartzCore 0x18dd0dbd4. The body is CA's layer-tree encoding: c15-era
            # bytes name layers "NSCGSWindow", "NSCGSWindow backing store" and "NSCGSWindow capture backdrop".
            # This server has no CoreAnimation renderer yet: the commit is kept unchanged and recorded as received and
            # NOT rendered. Nothing is drawn or claimed. No reply exists for this message.
            # Codex owns CA render decoding (wsl/arm64_ca_render.py): its Manager keeps the exact commit as pending work,
            # strictly for the measured one-way inline shape, and sends nothing. Without that module, the fallback below
            # keeps the bytes in the same not-rendered way.
            try:from arm64_ca_render import Manager
            except ImportError:Manager=None
            if Manager is not None:
                if getattr(self.kernel,'ca_render',None) is None:self.kernel.ca_render=Manager(self.kernel)
                return self.kernel.ca_render.enqueue(getattr(self,'layer_contexts',{}),message)
            context=next((c for c in getattr(self,'layer_contexts',{}).values() if c['port']==message['local']),None)
            if context is None:raise ValueError('CoreAnimation commit addressed an unknown layer-context endpoint')
            if message['descriptors']:raise ValueError(f"CoreAnimation commit with descriptors is not implemented: {message['descriptors']}")
            context.setdefault('commits',[]).append(bytes(message['body']))
            self.kernel.record(dict(kind='window',action='ca-commit received, not rendered',context=context['id'],bytes=len(message['body'])))
            return None
        if message['id']==30365:
            # SLSCopyApplicationPersistencePropertyListsForWindowList(cid, windows, count), stub 0x182a29600..7f0, measured in
            # client-claude3-occl-3 from AppKit's run-loop window update (0x18a5554c0): request complex, one OOL descriptor of
            # count u32 window IDs, NDR, u32 count. Reply 30465 checked at 0x182a296f4..760: complex, 56 bytes, one OOL
            # descriptor (type 1), NDR, u32 size equal to the OOL size; the data is read as a property list dictionary
            # (0x182699fc0) whose entries are applied per window. This server stores persistence lists only when a client
            # gives it one, and none has, so the true answer is an empty dictionary. Unknown windows stop.
            body=message['body'];descriptors=message['descriptors']
            if len(body)!=12 or len(descriptors)!=1 or descriptors[0].get('kind')!='ool':raise ValueError('Malformed WindowServer persistence-list request')
            count=struct.unpack_from('<I',body,8)[0];data=bytes(descriptors[0]['data'])
            if count>4096 or len(data)!=4*count:raise ValueError('Persistence-list window list differs from its count')
            for ident in struct.unpack(f'<{count}I',data):
                if ident not in self.windows:raise ValueError(f'Persistence list for unknown window {ident}')
            lists=plistlib.dumps({},fmt=plistlib.FMT_BINARY)
            return dict(id=30465,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(lists)),descriptors=[dict(kind='ool',data=lists)])
        if message['id']==30474:
            return self.window_query(message)
        if message['id']==40205:
            # QuartzCore0x18e0d3240..32d0: context setup is a send-only64B
            # message containing three COPY_SEND rights and no scalar body.
            # First right is the actual task NAME port from0x18dd0ccfc; second
            # comes from the client's context-port wrapper0x18dd0cdf0. Third
            # is optional (NULL in the captured client). Retain actual rights.
            descriptors=message['descriptors']
            context=next((c for c in getattr(self,'layer_contexts',{}).values() if c['port']==message['local']),None)
            if context is None:raise ValueError('Layer-context setup addressed an unknown endpoint')
            if message['body'] or len(descriptors)!=3 or any(d.get('kind')!='port' or d.get('disposition')!=17 for d in descriptors):
                raise ValueError('Malformed QuartzCore layer-context setup')
            names=tuple(d['name'] for d in descriptors)
            task=self.kernel.ports.get(names[0])
            if task is None or task['kind']!='task_name':raise ValueError('Layer-context setup did not supply a restricted task-name right')
            context['client_rights']=names;context['pid']=task['pid']
            return None
        if message['id']==40201:
            # Measured 2026-11-29 (real Xcode, project options sheet, typing): one-way to a layer context's own port, NDR then five u32
            # (0x1e, 0, 0x5c, 1, 1) and one MAKE_SEND_ONCE right. 0x5c is 92, the receive size real CA::Context::commit_transaction uses for its
            # sync-request replies (see arm64_ca_render.sync_part). INFERENCE: a sync request outside a commit; the client blocks on that right
            # until the server answers, and reads nothing from the answer. Answered at once, empty, as accepted commit syncs are.
            body=message['body'];descriptors=message['descriptors']
            context=next((c for c in getattr(self,'layer_contexts',{}).values() if c['port']==message['local']),None)
            if context is None:raise ValueError('QuartzCore request 40201 addressed an unknown layer-context endpoint')
            if len(body)!=28 or len(descriptors)!=1 or descriptors[0].get('kind')!='port' or descriptors[0].get('disposition')!=18:
                raise ValueError(f'Malformed QuartzCore request 40201: body={bytes(body).hex()} descriptors={descriptors}')
            name=descriptors[0]['name'];port=self.kernel.ports.get(name)
            self.kernel.record(dict(kind='ca-render',action='sync request 40201',context=context['id'],port=hex(name),words=list(struct.unpack_from('<5I',body,8))))
            if port is not None and port.get('receive'):
                from arm64_ipc import Message
                port['transit_refs']=max(0,port.get('transit_refs',0)-1)
                self.kernel._enqueue(name,Message(0,name,0,0,0,b'',destination_type=18,sender_audit=bytes(32)))
            return None
        if message['id']==40203:
            # _CASDeleteClient (QuartzCore 0x18dd35ea4..f14), from CA::Context::destroy when a window's context goes away; measured
            # on r85 after the simulator alert's OK: a 24-byte header-only message, MACH_SEND_MSG only (option 1, no reply port),
            # COPY_SEND to the context's own port. One-way, so nothing is answered. The context is marked deleted, not forgotten:
            # commits already saved for it still name it.
            if message['body'] or message['descriptors']:raise ValueError('Malformed QuartzCore delete-client message')
            context=next((c for c in getattr(self,'layer_contexts',{}).values() if c['port']==message['local']),None)
            if context is None:raise ValueError('Delete-client addressed an unknown layer-context endpoint')
            context['deleted']=True
            return None
        if message['id']==30208:
            # "CoalesceEventsInMask", _SLSCoalesceEventsInMask (SkyLight 0x1827f6420..): request NDR + u32 event mask;
            # reply 30308 simple, 36 bytes: NDR + return code (checks 0x1827f6534..550). Recorded per endpoint.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer coalesce-mask request')
            self.coalesce_masks=getattr(self,'coalesce_masks',{})
            self.coalesce_masks[message['local']]=struct.unpack_from('<I',message['body'],8)[0]
            return dict(id=30308,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==30247:
            # "GetDockRectWithReason", _SLSGetDockRectWithOrientation (stub SkyLight 0x182a23648): empty request; reply
            # 30347 simple, 60 bytes: NDR, return code, rect as 4 float32 (x,y,w,h; widened at 0x182a23828), then two u32
            # written to the caller's two out pointers (0x182a2381c). No Dock has registered with this server, so its stored
            # Dock rect and both words are zero (inferred: the server keeps only what a Dock would have set).
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer dock-rect query')
            rect,first,second=getattr(self,'dock',((0.0,0.0,0.0,0.0),0,0))
            return dict(id=30347,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i4fII',0,*rect,first,second),descriptors=[])
        if message['id']==34007:
            # One-way message (MACH_SEND_MSG only) to the server port, body NDR + the client's pid (getpid at SkyLight
            # 0x18282c1d4), sent from SLSGetDisplayBounds' path (0x18282c0d4) before it re-reads the shared display state
            # (0x18283ebe4). Recorded only; the display list itself is the 34003 reply.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer 34007 message')
            self.display_state_requests=getattr(self,'display_state_requests',[])
            self.display_state_requests.append(struct.unpack_from('<I',message['body'],8)[0])
            return None
        if message['id']==30209:
            # "SetSymbolicHotKeyWithOption", _SLSSetSymbolicHotKeyWithOptions(cid, key, hotkey<=264, options) at SkyLight
            # 0x182ae7938: request NDR, u64 value converted from the caller's four-character key by 0x1827f635c, u32 hotkey,
            # u32 options; reply 30309 simple, 36 bytes: NDR + return code. AppKit (0x18a3c8abc) sets hotkey 70. Recorded.
            body=message['body']
            if len(body)!=24 or message['descriptors']:raise ValueError('Malformed WindowServer symbolic-hotkey request')
            value,hotkey,options=struct.unpack_from('<QII',body,8)
            if hotkey>264:raise ValueError(f'WindowServer symbolic hotkey {hotkey} is out of the measured range')
            self.symbolic_hotkeys=getattr(self,'symbolic_hotkeys',{})
            self.symbolic_hotkeys[(message['local'],hotkey)]=dict(value=value,options=options)
            return dict(id=30309,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==30251:
            # _SLSSetGestureEventSubmask (SkyLight 0x1827f69dc..a0c): one-way message (MACH_SEND_MSG only, no reply port),
            # body NDR + u64 submask; the client caches the mask at connection+80. The server records it; no reply exists.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer gesture-submask message')
            self.gesture_submasks=getattr(self,'gesture_submasks',{})
            self.gesture_submasks[message['local']]=struct.unpack_from('<Q',message['body'],8)[0]
            return None
        if message['id']==30176:
            # "GetAppearanceTheme", _SLSGetAppearanceThemeLegacy (stub around SkyLight 0x182a257c0): empty request; reply
            # 30276 simple, 40 bytes: NDR, return code, u32 theme, which the function returns. AppKit (0x18b00afdc) reads
            # theme==1 as dark. The system appearance is the server's, as on a Mac (System Settings > Appearance sets it there):
            # LUMENWING_APPEARANCE=Dark makes it dark, 1; otherwise light, 0. Measured 2026-12-06: AppleInterfaceStyle in the
            # preferences (and as a launch argument) left Xcode light, since AppKit asks this server.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer appearance-theme query')
            theme=getattr(self,'appearance_theme',1 if os.environ.get('LUMENWING_APPEARANCE')=='Dark' else 0)
            return dict(id=30276,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iI',0,theme),descriptors=[])
        if message['id']==30456:
            # "GetDevices" (log tag at SkyLight 0x1826f3ac4): empty request; reply 30556 complex, 56 bytes, one OOL
            # descriptor whose size equals the trailing u32 after NDR (checks 0x1826f3afc..b48). The data goes through
            # 0x1826f3914 -> 0x182699fc0, a property list that must be a CFDictionary, kept in a SkyLight global.
            # This server has no devices of any kind yet, so the dictionary is empty (true for this server; real keys unknown).
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer GetDevices request')
            devices=plistlib.dumps(dict(getattr(self,'devices',{})),fmt=plistlib.FMT_BINARY)
            return dict(id=30556,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(devices)),descriptors=[dict(kind='ool',data=devices)])
        if message['id']==30117:
            # CGSSnarfAndDispatchDatagrams' fetch, client0x18269bf64, server
            # routine0x182b38c3c. With no ready buffer, real server0x182b38dc4
            # returns simple error1001 (36B, NDR+rc). Otherwise reply 30217,
            # complex56B: one OOL buffer of records, NDR, u32 size. Only real
            # queued records are sent: this server has received no input events.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer next-event request')
            connection=next((c for c in self.connections.values() if message['local'] in c['endpoints']),None)
            if connection is None:raise ValueError('Next-event request on an unknown connection endpoint')
            connection['legacy_event_polling']=True
            queued=connection.get('datagrams')
            if queued:
                data=bytes(queued);queued.clear()
                self.kernel.record(dict(kind='window-event',action='datagrams delivered',endpoint=hex(message['local']),bytes=len(data)))
                return dict(id=30217,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(data)),descriptors=[dict(kind='ool',data=data)])
            self.kernel.record(dict(kind='window-event',action='empty-event-queue',endpoint=hex(message['local']),result=1001))
            return dict(id=30217,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1001),descriptors=[])
        if message['id'] in (30504,29035): # 29035: the same page asked through the server root port, when the mapping is a console one: WS::RealtimeDisplayDataMapping::shmem 0x18283c140..188; reply 29135, same shape (0x182b1dd84..c4). r49, real -[NSAnimation _runBlocking] -> display link.
            # Refresh-timing shared memory, measured from the real display-1
            # request. Client0x182b30c3c checks reply30604: complex40B, one port.
            # Server routine0x182b547f0 returns the display's memory-entry right.
            # Client0x18283c194 maps it read-only, retains144 bytes; consumers
            # at0x18283c260/660 accept timing only when byte136 is1. This
            # software display has emitted no vblank sample, so validity stays
            # zero. INFERENCE: an all-zero not-yet-valid timing page represents
            # that state; no timestamps, refresh samples or vblanks invented.
            body=message['body']
            if len(body)!=12 or message['descriptors']:raise ValueError('Malformed WindowServer refresh-timing request')
            ident=struct.unpack_from('<I',body,8)[0]
            if ident!=self.DISPLAY['id']:raise ValueError(f'Refresh timing requested for unknown display {ident}')
            if not hasattr(self,'refresh_timing_memory') or not self.memory_alive((self.refresh_timing_memory,)):
                self.refresh_timing_memory=self.new_memory(144,f'display {ident} refresh timing; no vblank samples',1)
                if os.environ.get('LUMENWING_NOMINAL_REFRESH_PAGE')=='1' and os.environ.get('LUMENWING_HOST_VBLANK_PAGE')!='1':
                    # Opt-in: the page carries the same nominal fixed-rate timing the 33023 fallback below returns
                    # (phase 0, period from the advertised mode), so QuartzCore reads it from shared memory instead
                    # of asking this server several times a frame. No hardware vblank sample is claimed.
                    from arm64_display_timing import fixed_rate_page
                    region=(self.kernel.ports.get(self.refresh_timing_memory) or {}).get('region')
                    if region is not None:
                        region.write(0,fixed_rate_page(dict(phase=0,period=round(1_000_000_000/self.DISPLAY['refresh']))))
                        self.kernel.record(dict(kind='display',action='nominal-refresh-page',display=ident,period=round(1_000_000_000/self.DISPLAY['refresh'])))
            if os.environ.get('LUMENWING_HOST_VBLANK_PAGE')=='1':
                from arm64_display_timing import poll_refresh_page
                poll_refresh_page(self.kernel,force=True)
            self.kernel.record(dict(kind='display',action='refresh-timing-memory',display=ident,valid=getattr(self,'host_refresh_identity',None) is not None))
            return dict(id=message['id']+100,body=b'',descriptors=[dict(name=self.refresh_timing_memory,disposition=20)])
        if message['id']==33023:
            # Timing fallback after an invalid shared sample. Client0x182b21a28
            # requires reply33123 simple52B: NDR, rc, two u64 out values. Server
            # stub0x182b22de4 writes them at reply+36/+44. Wrapper0x18283fb14
            # converts both Mach times via0x1826f5824; its second value becomes
            # the nominal refresh interval. Mach time here: guest_clock ticks.
            # INFERRED field semantics: first = software-clock phase (epoch0),
            # second = nominal period from this server's advertised mode. These
            # are virtual timing choices, not measured hardware vblank samples.
            body=message['body']
            if len(body)!=12 or message['descriptors']:raise ValueError('Malformed WindowServer display-timing fallback request')
            ident=struct.unpack_from('<I',body,8)[0]
            if ident!=self.DISPLAY['id']:raise ValueError(f'Display timing requested for unknown display {ident}')
            refresh=self.DISPLAY['refresh']
            if refresh<=0:raise ValueError('Software display has no nominal refresh interval')
            phase=0;period=round(1_000_000_000/refresh)
            timing_path=os.environ.get('LUMENWING_HOST_VBLANK_FILE')
            if timing_path:
                from arm64_display_timing import host_timing
                observed=host_timing(timing_path)
                if observed is not None:
                    phase,period=observed['phase'],observed['period']
                    self.kernel.record(dict(kind='display',action='observed-dxgi-timing-fallback',display=ident,**observed))
                    return dict(id=33123,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iQQ',0,guest_time.ticks_from_ns(phase),guest_time.ticks_from_ns(period)),descriptors=[])
            self.kernel.record(dict(kind='display',action='nominal-timing-fallback',display=ident,phase=phase,period=period,hardwareSample=False))
            # Both values are Mach times (the client converts them with the timebase): ticks of guest_clock's 24 MHz counter.
            return dict(id=33123,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iQQ',0,guest_time.ticks_from_ns(phase),guest_time.ticks_from_ns(period)),descriptors=[])
        if message['id']==33027:
            # SLSCopyDisplayInfoDictionary, native wrapper0x182834988 and
            # MIG stub0x182b21afc..cd8. Request NDR+u32 display ID; reply
            #33127 complex56B, one OOL binary plist, NDR+u32 byte count.
            # Wrapper validates a CFDictionary through0x182699fc0. AppKit
            #0x18a3d05ec..6c8 asks optional DisplayTechnologyType (missing=>-1)
            # and DisplayFontAntialiasingFlags (missing=>0). Our virtual
            # display has no physical-panel technology and no subpixel flags.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed display-info dictionary query')
            ident=struct.unpack_from('<I',message['body'],8)[0]
            if ident!=self.DISPLAY['id']:raise ValueError(f'Display-info query for unknown display {ident}')
            info={'DisplayFontAntialiasingFlags':0}
            data=plistlib.dumps(info,fmt=plistlib.FMT_BINARY)
            self.kernel.record(dict(kind='display',action='info-dictionary',display=ident,properties=info))
            return dict(id=33127,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(data)),descriptors=[dict(kind='ool',data=data)])
        if message['id']==30554:
            # Stub at SkyLight 0x182b30ec4: empty request; reply 30654 simple, 40 bytes: NDR, return code, then a byte the
            # caller (0x1827c9de8, reached from _SLSDefaultConnection) stores in a SkyLight global. Its failure path logs
            # "Failed to get unified key mapping state:%d", so this is the server's unified key mapping state. The answer is
            # this server's own state: nothing has set it, so it is off (the initial value is inferred, not measured).
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer key-mapping state query')
            return dict(id=30654,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,int(getattr(self,'unified_key_mapping',False))),descriptors=[])
        if message['id']==30404:
            # SLSCopyWindowRoutingRecordsForScreenLocation 0x1829b8c08 (read in full): request 40 bytes, NDR, then the point as two
            # s32 (fcvtzs of the CGPoint doubles). Reply 30504 checked at 0x1829b8d08..d58: complex, 56 bytes, one OOL descriptor
            # (type 1), NDR, u32 == OOL size; the bytes are CGSPropertyListCreateWithSerializedBytesRequiringType(CFDictionary).
            # Anything not complex is destroyed and the client returns NULL. Real __XWindowRoutingRecordsForScreenLocation
            # 0x182b4d674: WSFindWindowAndHitTestResult at the point; no window -> RetCode 1000 (0x182b4da38), a simple reply.
            # A hit (Claude 3, read Nov 5 from 0x182b4d6d8..0x182b4d9b4 and the helpers it calls):
            #  - the hit test's out point (sp+8, reloaded at 0x182b4d780) is written by _CGXTransformPointToWindow inside _WSWindowHitTest
            #    0x1829ff3e8: the point in the window's own coordinates. This server keeps no window transforms, so it is point - origin.
            #  - window+1984 is its structural-region container. The walk's filter (std::function at 0x182a8c800) only collects regions
            #    region_pointer_cast<remote_region> accepts, each adding a record (owner connection, region context, point in region
            #    space). AppKit's tracking/structural regions (30393, _XAddStructuralRegionOfType -> WSGetNewTrackingRegion /
            #    WSGetNewStructuralRegion) are other classes, and this server creates no remote region, so none add a record here.
            #  - then always one record from create_routing_record_dictionary(u32 a, u32 b, CGPoint) 0x182a8c444 with a = the
            #    connection CGXWindow::resolve_activation_dependent_ownership returns (+80, its id; 0 if none), b = 0, the window point.
            #    Its keys, read from the cache's CFStrings, in order: "Connection ID"=a, "Context ID"=b, "Location"=
            #    CGPointCreateDictionaryRepresentation (X, Y). The ownership resolution is taken as the window's owning connection
            #    here (inferred: activation-dependent owners are not modelled).
            #  - outer CFDictionary: "WindowID" = CFNumber SInt32 of the window id (window+0), "Routing Records" = the array;
            #    serialized (CGSPropertyListCreateSerializedBytes) into the OOL reply above.
            # Use the same level, sublevel and stack as publish_layout. A stack
            # entry can represent the content carried by a glass window.
            # The real hit test also weighs the window's shape, alpha and event masks; this one uses SetWindowShape bounds.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer routing-records query')
            x,y=struct.unpack_from('<ii',message['body'],8);hits=[]
            stack={ident:i for i,ident in enumerate(getattr(self,'stack',()))}
            carried={glass:content for content,glass in getattr(self,'carried_by',{}).items()}
            for ordered,outer in self.windows.items():
                if not outer.get('ordered'):continue
                ident=carried.get(ordered,ordered)
                window=self.windows.get(ident)
                if not window:continue
                bounds=self.region_bounds(window.get('regions',{}).get('SetWindowShape',b''))
                if bounds is None or window.get('origin') is None:continue # no geometry yet (see the window query above): it cannot be under the point
                ox,oy=window['origin']
                if ox<=x<ox+bounds[2] and oy<=y<oy+bounds[3]:
                    order=(outer.get('level',0),outer.get('sublevel',0),stack.get(ordered))
                    hits.append((order,ident,window,ox,oy))
            if not hits:
                self.kernel.record(dict(kind='window',action='routing-records',x=x,y=y,hit=None))
                return dict(id=30504,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1000),descriptors=[])
            if len(hits)>1 and any(h[0][2] is None for h in hits):
                raise ValueError(f'Routing-records query at ({x},{y}) hits windows {[h[1] for h in hits]} with incomplete z-order')
            _,ident,window,ox,oy=max(hits,key=lambda hit:hit[0])
            owner=next((n for n,c in self.connections.items() if window['endpoint'] in c['endpoints']),None)
            if owner is None:raise ValueError(f'Routing-records query at ({x},{y}) hits window {ident}, whose owning connection is not known')
            local=dict(X=float(x-ox),Y=float(y-oy))
            data=plistlib.dumps({'WindowID':ident,'Routing Records':[{'Connection ID':owner,'Context ID':0,'Location':local}]},fmt=plistlib.FMT_BINARY)
            self.kernel.record(dict(kind='window',action='routing-records',x=x,y=y,hit=ident,connection=owner,location=(local['X'],local['Y'])))
            return dict(id=30504,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',len(data)),descriptors=[dict(kind='ool',data=data)])
        if message['id']==30407:
            # SLSPackagesSetWindowConstraints 0x182a28678 (read in full): one-way, 84 bytes, NDR, u32 window, six doubles from
            # d0..d5 (measured, codex-interaction-2: 75,128, 100000,100000, 480,352 for a 480x352 window; the names min/max/
            # current size are inferred). Real __XPackagesSetWindowConstraints 0x182b4dc8c: WSCheckWindowRights, then stores the six
            # doubles (48-byte packages data) and tells Spaces (PKGSpacesWindowDidUpdateConstraints); no reply. Kept here; no tiling.
            if len(message['body'])!=60 or message['descriptors']:raise ValueError('Malformed WindowServer window-constraints message')
            ident=struct.unpack_from('<I',message['body'],8)[0];values=struct.unpack_from('<6d',message['body'],12)
            known=ident in self.windows
            if known:self.windows[ident]['packages_constraints']=values
            self.kernel.record(dict(kind='window',action='packages-constraints',id=ident,values=values,accepted=known))
            return None
        if message['id']==30382:
            # SLSConnectionSetSpinning 0x1829cbb50: one-way, 36 bytes, NDR, then a byte (+32) and three zero bytes. Real _XConnectionSetSpinning 0x182b4beac: 1 marks the connection spinning and shows its wait cursor, anything else clears both.
            # Real caller here: HIToolbox's event code on the main thread, telling the server the app is or is not answering. This server keeps the state; no cursor is shown.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer set-spinning message')
            self.spinning=message['body'][8]==1
            self.kernel.record(dict(kind='window',action='spinning',spinning=self.spinning))
            return None
        if message['id']==30038:
            # Stub at SkyLight 0x182b2d6d0..74c, read in full, measured in client-claude1-draw-1. Reached from SLSReenableUpdateToken
            # (0x18285c4c8 -> 0x18285bfd0): one-way (MACH_SEND_MSG only, 40 bytes, no reply port), complex, no body, one port descriptor
            # with a send right read from the token object (+24). It is sent as AppKit ends a disabled-update section.
            # Inferred: the right is the token's. It is retained per endpoint; nothing is signalled on it, because no such event exists here.
            if message['body'] or len(message['descriptors'])!=1 or message['descriptors'][0].get('kind')!='port':
                raise ValueError('Malformed WindowServer 30038 message')
            self.update_tokens=getattr(self,'update_tokens',{})
            self.update_tokens.setdefault(message['local'],[]).append(message['descriptors'][0]['name'])
            return None
        if message['id']==30168:
            # SLSDoDeferredOrdering 0x1828ae138 (read in full): one-way, 68 bytes: NDR, the caller's PSN (high, low), u32 x2, u32 x3,
            # u32 x1, u64 x4 at +28 (the event time per the server's selector), u32 x5, u32 x6. Real __XDoDeferredOrdering 0x182b3c8b0
            # hands it to requestDeferredKitActivation:count:ordering:eventTime:windowID:, the click-to-activate-and-order-front
            # that AppKit defers to the mouse event. Measured, codex-interaction-2, on the first real mouse-down: window 1, x5 1.
            # Here only the case with nothing to do is answered: the process already front and the window already ordered in.
            # Anything else would need that activation/ordering logic, which is not read: stop by name.
            body=message['body']
            if len(body)!=44 or message['descriptors']:raise ValueError('Malformed WindowServer deferred-ordering message')
            high,low,second,third,ident=struct.unpack_from('<IIIII',body,8);event_time=struct.unpack_from('<Q',body,28)[0];fifth,sixth=struct.unpack_from('<II',body,36)
            front=getattr(self,'front_process',{}).get('psn')
            window=self.windows.get(ident)
            # r73: a real click on real Xcode's real sheet, window 10, which real code draws and treats as on screen though this server never saw it ordered. Inferred: its order went through real SkyLight's sls_transaction_commit_ca, which logs "commit with no context" at those moments, and never arrived. Nothing is ordered here on a guess; the state stays as it is, and the trace says so.
            if front!=(high,low) or window is None:
                raise ValueError(f'Deferred ordering for process {(high,low)} (front {front}), window {ident}: activation/ordering it would do is not implemented')
            self.kernel.record(dict(kind='window',action='deferred-ordering',psn=[high,low],window=ident,args=[second,third,fifth,sixth],event_time=event_time,effect='none: already front and ordered' if window.get('ordered') else 'none: front, and never seen ordered here'))
            return None
        if message['id']==32018:
            # SLSObscureCursor (stub ends 0x1827f1f0c): 36-byte request, NDR + u32 connection ID; reply 32118 checked at
            # 0x1827f1f58..88: simple, 36 bytes, NDR + RetCode. Real __XObscureCursor 0x182b26c40: CGXConnectionForConnectionID,
            # CGXCanConnectionSetCursor, then hides the cursor until it moves. Measured, claude3-key-1: AppKit sends it on a
            # real key-down (typing hides the pointer). Kept as state; no cursor is drawn here. Unknown connection: stop by name.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer obscure-cursor request')
            connection=struct.unpack_from('<I',message['body'],8)[0]
            if connection not in self.connections:raise ValueError(f'Obscure cursor for unknown connection {connection}')
            self.cursor_obscured=True
            self.kernel.record(dict(kind='window',action='obscure-cursor',connection=connection))
            return dict(id=32118,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==32022:
            # SLSGetSymbolicHotKeyRepresentation 0x182ae87a4; reply 32122 checked at 0x182ae895c..990: simple, 88 bytes (or 36 with an error),
            # NDR, RetCode, then a 52-byte CGSHotKeyRepresentation. Real __XGetSymbolicHotKeyRepresentation 0x182b26e74 ->
            # CGXGetSymbolicHotKeyRepresentation 0x1829a14a4: > 264 -> 1007; else zero the record, +0 = hot key, then copy the
            # session table entry (32 bytes): kind 0/1 copies +4/+8/+12 and +24/+0 into +40/+44, RetCode 0. Inferred, as for 32011:
            # this session's table is empty (all zero), so the record is the hot key then zeros. Measured: hot key 164.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer hot key representation query')
            hotkey=struct.unpack_from('<I',message['body'],8)[0]
            if hotkey>264:return dict(id=32122,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1007),descriptors=[])
            self.kernel.record(dict(kind='window',action='hotkey-representation',hotkey=hotkey))
            return dict(id=32122,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iI',0,hotkey)+bytes(48),descriptors=[])
        if message['id']==32013:
            # SLSIsSymbolicHotKeyEnabled (client 0x182ae7280 checks a simple 40-byte reply 32113). Real __XIsSymbolicHotKeyEnabled
            # 0x182b265dc: 36-byte request, NDR + u32 hot key; reply NDR, RetCode 0, u32 CGXIsSymbolicHotKeyEnabled 0x18284624c =
            # (hot key <= 264 and its bit not in the session's disabled mask), the mask 32014 sets. Measured: hot key 164.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer hot key enabled query')
            hotkey=struct.unpack_from('<I',message['body'],8)[0]
            enabled=int(hotkey<=264 and hotkey not in getattr(self,'disabled_hotkeys',set()))
            self.kernel.record(dict(kind='window',action='hotkey-is-enabled',hotkey=hotkey,enabled=enabled))
            return dict(id=32113,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iI',0,enabled),descriptors=[])
        if message['id']==32014:
            # SLSSetSymbolicHotKeyEnabled 0x182ae7798 (read in full): 40 bytes, NDR, u32 hot key (client refuses > 264 with 1007 itself),
            # u32 enabled. Reply 32114 checked at 0x182ae78a4..d4: simple, 36 bytes, NDR + RetCode. Real __XSetSymbolicHotKeyEnabled
            # 0x182b26650: hot key <= 264 sets or clears its bit in the session's disabled-hot-key mask (WSSymbolicHotKeyBitMask*), RetCode 0.
            # Measured, codex-interaction-2: hot key 156, enabled 0, during the first event pulls. Kept; no key handling here.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer hot key enable request')
            hotkey,enabled=struct.unpack_from('<II',message['body'],8)
            if hotkey>264:raise ValueError(f'Hot key {hotkey} above 264: the real server answer for this path is not read')
            self.disabled_hotkeys=getattr(self,'disabled_hotkeys',set())
            if enabled:self.disabled_hotkeys.discard(hotkey)
            else:self.disabled_hotkeys.add(hotkey)
            self.kernel.record(dict(kind='window',action='hotkey-enabled',hotkey=hotkey,enabled=enabled))
            return dict(id=32114,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0),descriptors=[])
        if message['id']==30082:
            # GetWindowShmemReference, named in real CGSWindowGetMappedImpl, SkyLight 0x182996b84, read: a 36-byte request, NDR then the window; a plain reply 30182, 36 bytes, NDR and RetCode, on failure. Measured on r72: window -1, from real AppKit's tracking areas, under add_structural_region_of_type. No such window: 1001, kCGErrorIllegalArgument, from memory. A real window's reference is not implemented and stops by name.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer window shmem request')
            ident=struct.unpack_from('<I',message['body'],8)[0]
            if ident in self.windows:raise ValueError(f'WindowServer shmem reference for real window {ident} is not implemented')
            return dict(id=30182,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1001),descriptors=[])
        if message['id']==30070:
            # A window's owner and rights. Real client _window_update_rights_cache, SkyLight 0x182996f38, read: a 36-byte request, NDR then the window; reply 30170, simple, 48 bytes: NDR, RetCode, owner connection and rights stored at the window cache's +36 and +40, and a word at +132 which, if changed, invalidates that cache.
            # Measured asker: real SLSGetWindowEventMask, r71, for window 6. The owner is the connection holding the window's endpoint, as elsewhere here. Inferred: 7, all the rights an owner has; real SLSGetWindowEventMask tests bit 1 only. The last word stays 0, as nothing here changes it. An unknown window stops by name.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer window rights request')
            ident=struct.unpack_from('<I',message['body'],8)[0]
            window=self.windows.get(ident)
            if window is None:raise ValueError(f'WindowServer window rights for window {ident}, which this server does not hold')
            owner=next((n for n,c in self.connections.items() if window['endpoint'] in c['endpoints']),None)
            if owner is None:raise ValueError(f'WindowServer window rights: window {ident} has no owning connection')
            return dict(id=30170,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iIII',0,owner,7,0),descriptors=[])
        if message['id']==30151:
            # One-way (send only, no reply port, 44 bytes), real SkyLight's __CPSNoticeNewConnection_block_invoke 0x18289d9ec, on a dispatch queue when this process opens one more connection, r76 under real NSLocalSavePanel. Body as measured: NDR, then 12 bytes whose meaning was not read. This server keeps no process table of connections, so nothing here reads it: recorded only.
            if len(message['body'])!=20 or message['descriptors']:raise ValueError('Malformed WindowServer new-connection notice')
            self.kernel.record(dict(kind='window',action='new-connection-notice',body=message['body'].hex()))
            return None
        if message['id']==30088:
            # One-way, sent by SLSSetMouseFocusWindow, SkyLight 0x1829b8a3c, from real -[NSWindow] ordering, r73's real workspace window: NDR, u32 window. Only the option word was read (send only). Kept; this server sends each pointer event to the window named by the viewer, so nothing reads it yet.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer mouse focus request')
            self.mouse_focus_window=struct.unpack_from('<I',message['body'],8)[0]
            return None
        if message['id']==30053:
            # One-way, sent by SLSSetBackgroundEventMask, SkyLight 0x1827f6778, through stub 0x1826a0d20, read in full, r72's stop 11: one out-of-line region (pointer x2, size w3), NDR, u32 at +8, u32 size at +12, u8 at +16, three zero bytes.
            # Inferred from the name: which events this client wants while in the background. This server only ever sends events to the window clicked, so the mask is kept and changes nothing here.
            if len(message['body'])!=20 or len(message['descriptors'])!=1 or message['descriptors'][0].get('kind')!='ool':raise ValueError('Malformed WindowServer background-event-mask request')
            self.background_event_mask=dict(value=struct.unpack_from('<I',message['body'],8)[0],flag=message['body'][16],data=bytes(message['descriptors'][0]['data']))
            return None
        if message['id']==30335:
            # SLSSpaceGetType(cid, space), SkyLight up to 0x182972ae0, read, r72's stop 13: NDR, u64 space at +8; reply 30435, simple, 40 bytes: NDR, return code, u32 type at +36. AppKit's caller 0x18a87db48 asks whether the type is 4.
            # Inferred, as for 30373: this server has no fullscreen or other special spaces, so every space is an ordinary desktop, 0. Not read: which numbers the real types use, beyond 4 being what AppKit tests.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer space-type request')
            return dict(id=30435,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iI',0,0),descriptors=[])
        if message['id']==30646:
            # SLSPackagesCancelWindowDrag, SkyLight, stub read to 0x182b05bf8, r72's stop 14: one-way, header only. This server never starts a window drag, so there is none to cancel.
            if message['body'] or message['descriptors']:raise ValueError('Malformed WindowServer cancel-drag request')
            return None
        if message['id']==30392:
            # SLSSetPressureConfigurationOverride, SkyLight, stub read to 0x1826f0834, r72's stop 15: one-way; one out-of-line bplist of behaviours, NDR, u64 at +8, u32 size at +16. This server sends no pressure events, so the override is kept and changes nothing.
            if len(message['body'])!=20 or len(message['descriptors'])!=1 or message['descriptors'][0].get('kind')!='ool':raise ValueError('Malformed WindowServer pressure-configuration request')
            self.pressure_override=bytes(message['descriptors'][0]['data'])
            return None
        if message['id']==30391:
            # SLSActuateDeviceWithPattern(cid, device, pattern, flags), SkyLight 0x1826f05b8, read in full 2026-12-06: one-way (mach_msg send only, 56 bytes):
            # NDR, u64 device at +8, u64 pattern at +16, u64 at +24. AppKit's -[NSTrackpadHapticFeedbackPerformer _performFeedbackPattern:] sends it for a
            # trackpad haptic (device 0, pattern 15 when the pattern is below 3). This server has no Force Touch trackpad, so nothing actuates; kept for the trace.
            if len(message['body'])!=32 or message['descriptors']:raise ValueError('Malformed WindowServer haptic actuation request')
            device,pattern,flags=struct.unpack_from('<QQQ',message['body'],8)
            self.kernel.record(dict(kind='window',action='haptic',device=device,pattern=pattern,flags=flags))
            return None
        if message['id']==30167:
            # SLSBlockWindowOrdering, SkyLight, read to 0x1828ae12c, r72's stop 16: NDR, u32 at +8; reply 30267, simple, 40 bytes: NDR, return code, u32 at +36; the function returns rc==0 && u32!=0. AppKit's caller 0x18a9b08c0 does not use the answer.
            # Inferred from the name: this server orders windows only when asked, so blocking changes nothing. The value is kept and the request succeeds.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer block-ordering request')
            self.ordering_block=struct.unpack_from('<I',message['body'],8)[0]
            return dict(id=30267,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iI',0,1),descriptors=[])
        if message['id']==30160:
            # SLSRemoveTrackingArea, SkyLight, stub read to 0x1829af3ec, r72's stop 20: one-way; NDR, u32 window at +8, u64 tracking area at +12. This server posts no enter or exit events of its own, so there is nothing to stop; the removal is recorded.
            if len(message['body'])!=20 or message['descriptors']:raise ValueError('Malformed WindowServer remove-tracking-area request')
            self.kernel.record(dict(kind='window',action='remove-tracking-area',window=struct.unpack_from('<I',message['body'],8)[0],area=struct.unpack_from('<Q',message['body'],12)[0]))
            return None
        if message['id']==32017:
            # One-way, sent by SLSShowCursor, SkyLight 0x1827f1c24, through stub 0x1826a2d30, read in full, r72's stop 10: NDR, u32 at +8, u8 flag at +12, three zero bytes; mach_msg send only. SLSShowCursor sends flag 0.
            # Inferred: the u32 names a display and the flag means hidden. This server draws no cursor of its own (the viewer shows Windows' pointer), so the state is kept and nothing is drawn.
            if len(message['body'])!=16 or message['descriptors']:raise ValueError('Malformed WindowServer cursor request')
            self.cursor_hidden=bool(message['body'][12]);self.kernel.record(dict(kind='display',action='cursor',display=struct.unpack_from('<I',message['body'],8)[0],hidden=self.cursor_hidden))
            return None
        if message['id']==30473:
            # SLSIsDisplayChangedSeedValid(cid, seed), SkyLight 0x1828356dc, read in full, r72's stop 9: a 36-byte request with the seed at body +8;
            # reply 30573, simple, 40 bytes: NDR, return code, u8 at +36; the function returns rc==0 && byte. No display change happens here, so
            # only this server's own seed is valid, the one its 34003 reply sends. AppKit's caller 0x18ab2d6f0 passes the answer on, inverted.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer display-seed request')
            valid=struct.unpack_from('<I',message['body'],8)[0]==self.DISPLAY_CHANGED_SEED
            return dict(id=30573,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,valid),descriptors=[])
        if message['id']==30479:
            # SLSValidateUnobscuredLayerSecurityToken (client SkyLight 0x1829b9668, called by -[NSOcclusionDetectionView validateNoOcclusionSinceToken:]
            # at AppKit 0x18aa75068 whenNSLocalSavePanel's default Create button fires); real server __XValidateUnobscuredRemoteRegionSecurityToken
            # 0x182b52b3c..c54: simple 44-byte request, NDR, u32 context at +32, u64 token at +36. Checks that the connection endpoint is known (else 1003),
            # the context is currently unobscured (+536 == 1), and its stored unobscured timestamp (+544) <= token (0x182b52bc0..bc4); reply 30579 simple,
            # 40 bytes: NDR, RetCode 0, u8 valid at +36.
            if len(message['body'])!=20 or message['descriptors']:raise ValueError('Malformed WindowServer unobscured-token validation request')
            if not any(message['local'] in c['endpoints'] for c in self.connections.values()):
                raise ValueError('WindowServer unobscured-token validation on an unknown connection endpoint')
            context,token=struct.unpack_from('<IQ',message['body'],8)
            tokens=getattr(self,'unobscured_tokens',{})
            valid=int(context in getattr(self,'unobscured_told',set()) and context in tokens and tokens[context]<=token)
            self.kernel.record(dict(kind='window',action='validate-unobscured-token',context=context,token=token,valid=valid))
            return dict(id=30579,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<iB3x',0,valid),descriptors=[])
        if message['id']==32015:
            # SLSGetSymbolicHotKeyValuesAndStates, SkyLight, client read at 0x182ae7408..0x182ae7640, r72's stop 12: NDR, u32 count at +8, then count u32 ids; reply 32115. A 36-byte reply with a nonzero return code is returned as is, and HIToolbox's caller 0x18eefed74 branches past on any failure.
            # As for 32011 next to it: this server's session has no hot keys, so it answers 1007 for the whole list. Inferred; the real server's stub for this one was not read.
            count=struct.unpack_from('<I',message['body'],8)[0] if len(message['body'])>=12 else None
            if count is None or len(message['body'])!=12+4*count or message['descriptors']:raise ValueError('Malformed WindowServer hot key list request')
            return dict(id=32115,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1007),descriptors=[])
        if message['id']==32011:
            # SLSGetSymbolicHotKeyValue. Real server stub, SkyLight 0x182b26430, read in full: a 36-byte request, NDR then the hot key number; number above 264, or
            # a session table entry (via 0x1829a1444, 32 bytes each) whose +0 is not 1, answers RetCode 1007 in 36 bytes.
            # Inferred: this server's session has no hot keys, so every entry is undefined. Who fills a real session's table is unread; a real Mac may define some.
            if len(message['body'])!=12 or message['descriptors']:raise ValueError('Malformed WindowServer symbolic hot key request')
            return dict(id=32111,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',1007),descriptors=[])
        import arm64_scout
        if arm64_scout.enabled():
            arm64_scout.note(self.kernel,'windowserver',f"{message['id']}: {len(message['body'])} bytes, {len(message['descriptors'])} descriptors",f'MIG {arm64_scout.MIG_BAD_ID}')
            if not message.get('remote'):return None # One-way: no reply exists to carry an error.
            return dict(id=message['id']+100,body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',arm64_scout.MIG_BAD_ID),descriptors=[]) # mig_reply_error_t.
        raise ValueError(f"WindowServer request {message['id']} needs implementation; body={message['body'].hex()} descriptors={message['descriptors']}")
