"""Opt-in route C capture: all drawing and conversion executes in Apple code.

The embedding harness must schedule this on the main guest thread at a safe
application boundary. It does not decode CA commits or modify Apple binaries.
"""
import hashlib
import json
import pathlib
import struct
import os
import time

OBJC='/usr/lib/libobjc.A.dylib'
APPKIT='/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit'
CF='/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation'
CG='/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics'
IOS='/System/Library/Frameworks/IOSurface.framework/Versions/A/IOSurface'


def capture_sequence(kernel, bridge, directory, evidence_directory, on_complete=None, frame_methods=(), inspect_layers=False, disable_title_layers=False):
    from arm64_callbacks import Invocation, Sequence
    from unicorn import arm64_const as regs
    if kernel.current.ident != 1:
        raise ValueError('AppKit capture requires the main guest thread')
    allowed={'drawFrame:','_drawTitleBar:','_drawTitleStringInClip:'}
    if not isinstance(frame_methods,(list,tuple)) or any(name not in allowed for name in frame_methods):
        raise ValueError('Unsupported explicit native frame render method')
    if 'drawFrame:' in frame_methods and '_drawTitleBar:' in frame_methods:
        raise ValueError('drawFrame: can call _drawTitleBar:; do not draw the same native frame twice')
    if type(disable_title_layers) is not bool:raise ValueError('disable_title_layers must be an explicit boolean')
    uc=kernel.machine
    cache=bridge.cache
    selectors={}
    symbols={}
    report=dict(route='C: native AppKit bitmap capture, not CA server rendering',
                executable=kernel.main_path, windows=[], complete=False, explicit_native_frame_methods=list(frame_methods),temporary_disable_title_layers=disable_title_layers)
    evidence=pathlib.Path(evidence_directory)
    evidence.mkdir(parents=True,exist_ok=True)
    # Callbacks restores X/Q/SP. Keep flags too at this asynchronous boundary.
    flags={r:uc.reg_read(r) for r in (regs.UC_ARM64_REG_NZCV,regs.UC_ARM64_REG_FPCR,regs.UC_ARM64_REG_FPSR)}

    def symbol(image,name):
        key=(image,name)
        if key not in symbols:symbols[key]=cache.lookup(image,'_'+name)
        return symbols[key]

    def call(image,name,args=(),fp=(),rect=False):
        value=yield symbol(image,name),args,fp,rect,name
        return value

    def msg(obj,name,args=(),fp=(),rect=False):
        if name not in selectors:
            selectors[name]=yield from call(OBJC,'sel_registerName',(bridge.alloc(name.encode()+b'\0'),))
        value=yield symbol(OBJC,'objc_msgSend'),(obj,selectors[name],*args),fp,rect,name
        return value

    def layer_tree(layer,depth=0,budget=None):
        budget=[256] if budget is None else budget
        if not layer:return None
        budget[0]-=1
        if depth>24 or budget[0]<0:raise ValueError('Native layer inspection exceeds budget')
        name=yield from call(OBJC,'object_getClassName',(layer,))
        result=dict(address=hex(layer),class_name=bridge.cstring(name).decode('utf8','replace'))
        for key,selector,kind in [('bounds','bounds',True),('position','position','point'),('opacity','opacity','float'),
                                   ('hidden','isHidden',False),('masksToBounds','masksToBounds',False),
                                   ('geometryFlipped','isGeometryFlipped',False)]:
            result[key]=yield from msg(layer,selector,rect=kind)
        held=yield from msg(layer,'contents')
        if held:
            name=yield from call(OBJC,'object_getClassName',(held,))
            result['contents_class']=bridge.cstring(name).decode('utf8','replace')
        children=yield from msg(layer,'sublayers')
        count=yield from msg(children,'count')
        if count>128:raise ValueError('Native layer child count exceeds budget')
        result['children']=[]
        for index in range(count):
            child=yield from msg(children,'objectAtIndex:',(index,))
            result['children'].append((yield from layer_tree(child,depth+1,budget)))
        return result

    def find_title_views(view,inside=False,depth=0,budget=None):
        budget=[256] if budget is None else budget
        budget[0]-=1
        if depth>24 or budget[0]<0:raise ValueError('Native title-view traversal exceeds budget')
        pointer=yield from call(OBJC,'object_getClassName',(view,))
        name=bridge.cstring(pointer).decode('utf8','replace')
        inside=inside or 'NSTitlebarContainerView' in name
        found=[]
        if inside and (yield from msg(view,'wantsLayer')):
            found.append(dict(view=view,class_name=name))
        children=yield from msg(view,'subviews')
        count=yield from msg(children,'count')
        if count>128:raise ValueError('Native title-view child count exceeds budget')
        for index in range(count):
            child=yield from msg(children,'objectAtIndex:',(index,))
            found.extend((yield from find_title_views(child,inside,depth+1,budget)))
        return found

    def run():
        app=struct.unpack('<Q',bridge.read(symbol(APPKIT,'NSApp'),8))[0]
        if not app:raise ValueError('Native NSApp does not exist yet')
        windows=yield from msg(app,'windows')
        count=yield from msg(windows,'count')
        if count>64:raise ValueError('Capture window count exceeds 64')
        for index in range(count):
            window=yield from msg(windows,'objectAtIndex:',(index,))
            ident=yield from msg(window,'windowNumber')
            state=kernel.launchd.windowserver.windows.get(ident)
            if not state or not state.get('ordered'):continue
            if not (yield from msg(window,'isVisible')):continue
            content=yield from msg(window,'contentView')
            root=(yield from msg(content,'superview')) or content
            bounds=yield from msg(root,'bounds',rect=True)
            if inspect_layers:
                tree=yield from layer_tree((yield from msg(root,'layer')))
                (evidence/f'window-{ident}-layers.json').write_text(json.dumps(tree,indent=2))
            title_views=[]
            if disable_title_layers:
                # Experiment with a real NSView backing preference, never new
                # artwork/objects/geometry. Retain and restore actual views.
                title_views=yield from find_title_views(root)
                for item in title_views:yield from msg(item['view'],'retain')
                for item in reversed(title_views):yield from msg(item['view'],'setWantsLayer:',(0,))
                yield from msg(root,'layoutSubtreeIfNeeded')
            rep=yield from msg(root,'bitmapImageRepForCachingDisplayInRect:',fp=bounds)
            if not rep:raise ValueError('AppKit refused its real capture bitmap')
            yield from msg(root,'cacheDisplayInRect:toBitmapImageRep:',(rep,),fp=bounds)
            if frame_methods:
                # Explicit experiment on this existing native frame. Its real
                # state/bounds drive Apple's own renderer; no host-painted art.
                cls=yield from call(OBJC,'objc_getClass',(bridge.alloc(b'NSGraphicsContext\0'),))
                native_context=yield from msg(cls,'graphicsContextWithBitmapImageRep:',(rep,))
                yield from msg(cls,'saveGraphicsState')
                yield from msg(cls,'setCurrentContext:',(native_context,))
                for method in frame_methods:
                    yield from msg(root,method,fp=bounds)
                yield from msg(native_context,'flushGraphics')
                yield from msg(cls,'restoreGraphicsState')
            width=yield from msg(rep,'pixelsWide')
            height=yield from msg(rep,'pixelsHigh')
            if not 0<width<=16384 or not 0<height<=16384:raise ValueError('Capture dimensions outside supported range')
            image=yield from msg(rep,'CGImage')
            if not image:raise ValueError('Real NSBitmapImageRep has no CGImage')
            dictionary=yield from call(CF,'CFDictionaryCreateMutable',(0,0,symbol(CF,'kCFTypeDictionaryKeyCallBacks'),symbol(CF,'kCFTypeDictionaryValueCallBacks')))
            for name,value in [('kIOSurfaceWidth',width),('kIOSurfaceHeight',height),('kIOSurfaceBytesPerElement',4),('kIOSurfacePixelFormat',0x42475241)]:
                number=yield from call(CF,'CFNumberCreate',(0,3,bridge.alloc(struct.pack('<i',value))))
                key=struct.unpack('<Q',bridge.read(symbol(IOS,name),8))[0]
                yield from call(CF,'CFDictionarySetValue',(dictionary,key,number))
                yield from call(CF,'CFRelease',(number,))
            surface=yield from call(IOS,'IOSurfaceCreate',(dictionary,))
            if not surface:raise ValueError('Apple IOSurfaceCreate refused the capture surface')
            seed=bridge.alloc(bytes(4))
            if (yield from call(IOS,'IOSurfaceLock',(surface,0,seed))):raise ValueError('Capture IOSurface lock failed')
            address=yield from call(IOS,'IOSurfaceGetBaseAddress',(surface,))
            stride=yield from call(IOS,'IOSurfaceGetBytesPerRow',(surface,))
            space=yield from call(CG,'CGColorSpaceCreateDeviceRGB')
            context=yield from call(CG,'CGBitmapContextCreate',(address,width,height,8,stride,space,0x2002))
            if not context:raise ValueError('Apple rejected BGRA capture context')
            opaque=bool((yield from msg(window,'isOpaque')))
            if opaque:
                # NSView's cache is transparent outside its drawn content.
                # Composite it over this actual opaque window's own native
                # background, through Apple CoreGraphics, as a window backing
                # store needs. Never invent a color or draw control artwork.
                background=yield from msg(window,'backgroundColor')
                color=yield from msg(background,'CGColor')
                if not color:raise ValueError('Opaque NSWindow has no native background CGColor')
                yield from call(CG,'CGContextSetFillColorWithColor',(context,color))
                yield from call(CG,'CGContextFillRect',(context,),fp=(0.,0.,float(width),float(height)))
            yield from call(CG,'CGContextDrawImage',(context,image),fp=(0.,0.,float(width),float(height)))
            yield from call(CG,'CGContextFlush',(context,))
            if (yield from call(IOS,'IOSurfaceUnlock',(surface,0,seed))):raise ValueError('Capture IOSurface unlock failed')
            sid=yield from call(IOS,'IOSurfaceGetID',(surface,))
            actual=kernel.iosurfaces.get(sid)
            if not actual or not __import__('arm64_iosurface').touched(actual):raise ValueError('Apple capture made no pixel writes')
            # Explicit route C association, obtained from this real NSWindow.
            state['surface']=sid
            path=kernel.iosurfaces.publish(sid,window_id=ident,frame_dir=directory,source='guest')
            pixels=bytes(uc.mem_read(address,stride*height))
            receipt=dict(window_id=ident,surface_id=sid,width=width,height=height,stride=stride,
                         guest_write_generation=actual.generation,sha256=hashlib.sha256(pixels).hexdigest(),frame=str(path),
                         native_window_background=opaque)
            if title_views:receipt['temporary_title_layer_views']=[item['class_name'] for item in title_views]
            report['windows'].append(receipt)
            (evidence/f'window-{ident}.bgra').write_bytes(pixels)
            (evidence/'capture.json').write_text(json.dumps(report,indent=2))
            kernel.record(dict(kind='native-window-capture',**receipt))
            for item in title_views:yield from msg(item['view'],'setWantsLayer:',(1,))
            for item in title_views:yield from msg(item['view'],'release')
            yield from call(CG,'CGContextRelease',(context,))
            yield from call(CG,'CGColorSpaceRelease',(space,))
            yield from call(CF,'CFRelease',(dictionary,))
            # Retain the app-created IOSurface while the viewer subscription lives.
        if not report['windows']:raise ValueError('No visible ordered native NSWindow was available for capture')
        native_calls=[dict(event) for event in bridge.callbacks.events if event.get('label','').startswith('capture: ')]
        (evidence/'native-calls.json').write_text(json.dumps(native_calls,indent=2))
        report['native_call_trace']=str(evidence/'native-calls.json')
        report['complete']=True
        (evidence/'capture.json').write_text(json.dumps(report,indent=2))

    iterator=run()

    def make(request):
        # Each yielded request resumes only after its genuine guest call returns.
        address,args,fp,rect,label=request
        result={}
        def begin():
            for index,value in enumerate(fp):
                uc.reg_write(getattr(regs,f'UC_ARM64_REG_D{index}'),struct.unpack('<Q',struct.pack('<d',value))[0])
        def complete():
            if rect=='float':result['value']=struct.unpack('<f',struct.pack('<I',uc.reg_read(regs.UC_ARM64_REG_S0)))[0]
            elif rect:result['value']=tuple(struct.unpack('<d',struct.pack('<Q',uc.reg_read(getattr(regs,f'UC_ARM64_REG_D{i}'))))[0] for i in range(2 if rect=='point' else 4))
            else:result['value']=uc.reg_read(regs.UC_ARM64_REG_X0)
        def follow():
            try:return make(iterator.send(result['value']))
            except StopIteration:
                for register,value in flags.items():uc.reg_write(register,value)
                if on_complete is not None:on_complete(report)
                return None
        return Sequence([Invocation(address,args,'capture: '+label,complete=complete,begin=begin)],result=follow)

    try:return make(next(iterator))
    except StopIteration:return Sequence([])


def request_path():
    path=os.environ.get('LUMENWING_NATIVE_CAPTURE_REQUEST')
    if not path:
        live=os.environ.get('LUMENWING_LIVE_DIR')
        if not live:return None
        path=str(pathlib.Path(live)/'capture-native-window.json')
    return pathlib.Path(path)


def start_capture(kernel,request,resume,boundary,entry=None):
    """Called only with Unicorn stopped, before the real event-fetch prologue."""
    if not request.is_file():return
    values=json.loads(request.read_text())
    if values.get('finish_probe') is True:
        if not kernel.main_path.endswith('/AppKitClient'):
            raise ValueError('Explicit probe finish is restricted to our AppKitClient fixture')
        request.with_suffix('.status.json').write_text(json.dumps(dict(status='probe ended by explicit developer request',notGuestFailure=True,boundary=boundary),indent=2))
        request.unlink()
        raise ValueError('Client measurement limit: explicitly finished native capture probe; not a guest failure')
    bridge=getattr(kernel.read,'__self__',None)
    if bridge is None:raise ValueError('Native capture has no guest bridge')
    status=request.with_suffix('.status.json')
    def complete(report):
        kernel.native_capture_running=False
        if entry is not None:kernel.native_capture_resume_entry=entry
        status.write_text(json.dumps(dict(status='completed',boundary=boundary,capture=report),indent=2))
    # Validate/construct before claiming the request; failures leave it reviewable.
    sequence=capture_sequence(kernel,bridge,values['frame_dir'],values['evidence_dir'],on_complete=complete,
                              frame_methods=values.get('frame_methods',()),inspect_layers=values.get('inspect_layers',False),
                              disable_title_layers=values.get('disable_title_layers',False))
    status.write_text(json.dumps(dict(status='running',application=kernel.main_path,boundary=boundary,request=values),indent=2))
    request.unlink()
    kernel.native_capture_running=True
    bridge.callbacks.schedule(sequence,resume)
    kernel.record(dict(kind='native-window-capture',action='scheduled',request=str(request),boundary=boundary))


def forget_translated_entry(kernel):
    """A code hook does not reach a block Unicorn has already translated (2.1.4, measured: 0 hits, then 1 once the block is gone). Real Xcode had pulled events before its window was
    ordered, so the hook never fired on r49 though its main thread went through that address. Forget all translated code, once: it is translated again as it runs."""
    kernel.machine.ctl_flush_tb();kernel.native_capture_entry_forgotten=True


def install_event_entry_hook(kernel,bridge):
    """Ask real objc4 for the exact IMP, then observe its entry without patching it."""
    from arm64_callbacks import Invocation,Sequence
    from unicorn import UC_HOOK_CODE,arm64_const as regs
    uc=kernel.machine;cache=bridge.cache;found={}
    found['app']=struct.unpack('<Q',bridge.read(cache.lookup(APPKIT,'_NSApp'),8))[0]
    if not found['app']:raise ValueError('Native NSApp does not exist for event observer')
    flags={register:uc.reg_read(register) for register in (regs.UC_ARM64_REG_NZCV,regs.UC_ARM64_REG_FPCR,regs.UC_ARM64_REG_FPSR)}
    bridge.native_capture_needs_runner=True
    kernel.native_capture_installing=True
    def save(key):found[key]=uc.reg_read(regs.UC_ARM64_REG_X0)
    def method_args():
        uc.reg_write(regs.UC_ARM64_REG_X0,found['class'])
        uc.reg_write(regs.UC_ARM64_REG_X1,found['selector'])
    def internal_args():
        uc.reg_write(regs.UC_ARM64_REG_X0,found['class'])
        uc.reg_write(regs.UC_ARM64_REG_X1,found['internal_selector'])
    def installed():
        address=found['implementation']
        executable=False
        if address:
            try:executable=bool(cache.mapping(address).protection&4)
            except ValueError:
                image=bridge.loader.image_containing(address)
                executable=image is not None and any(prot&4 and vm+image.slide<=address<vm+image.slide+size for vm,size,off,length,prot in image.segments)
        if not executable:
            raise ValueError('Native NSApplication event method has no executable IMP')
        runner=getattr(bridge,'native_capture_runner',None)
        if runner is None:raise ValueError('Native capture event hook has no stopped runner')
        def watching(selector,boundary):
            def entered(machine,where,size,user):
                if getattr(getattr(kernel,'current',None),'ident',None)!=1:return
                if machine.reg_read(regs.UC_ARM64_REG_X0)!=found['app'] or machine.reg_read(regs.UC_ARM64_REG_X1)!=selector:return
                if getattr(kernel,'native_capture_running',False):return
                if getattr(kernel,'native_capture_resume_entry',None)==where:
                    kernel.native_capture_resume_entry=None;return
                request=request_path()
                if request is not None and request.is_file():
                    runner.defer(lambda:start_capture(kernel,request,where,boundary,entry=where))
            return entered
        kernel.native_capture_event_hook=uc.hook_add(UC_HOOK_CODE,watching(found['selector'],'NSApplication nextEvent entry'),begin=address,end=address)
        # Real Xcode's license window runs in a modal loop, whose event pull was not read to its end. AppKit also has _nextEventMatchingEventMask:untilDate:inMode:dequeue:.
        # Watching its entry too can only add a chance to capture: the request is one-shot, and if the public method calls it the public hook has already fired. Inferred: its entry is as safe as the public one's.
        internal=found.get('internal_implementation')
        if internal and internal!=address:
            try:internal_executable=bool(cache.mapping(internal).protection&4)
            except ValueError:internal_executable=False
            if internal_executable:kernel.native_capture_internal_hook=uc.hook_add(UC_HOOK_CODE,watching(found['internal_selector'],'NSApplication internal nextEvent entry'),begin=internal,end=internal)
        forget_translated_entry(kernel)
        kernel.native_capture_installing=False
        bridge.native_capture_needs_runner=False
        kernel.record(dict(kind='native-window-capture',action='event-entry-hook-installed',address=hex(address)))
        request=request_path()
        if request is not None:
            request.with_suffix('.hook.json').write_text(json.dumps(dict(status='waiting for native event entry',address=hex(address),app=hex(found['app']),app_class=hex(found['class'])),indent=2))
        for register,value in flags.items():uc.reg_write(register,value)
    calls=[
        Invocation(cache.lookup(OBJC,'_object_getClass'),(found['app'],),'capture-hook: object_getClass of actual NSApp',complete=lambda:save('class')),
        Invocation(cache.lookup(OBJC,'_sel_registerName'),(bridge.alloc(b'nextEventMatchingMask:untilDate:inMode:dequeue:\0'),),'capture-hook: sel_registerName',complete=lambda:save('selector')),
        Invocation(cache.lookup(OBJC,'_class_getMethodImplementation'),label='capture-hook: class_getMethodImplementation',begin=method_args,complete=lambda:save('implementation'))]
    calls+=[
        Invocation(cache.lookup(OBJC,'_sel_registerName'),(bridge.alloc(b'_nextEventMatchingEventMask:untilDate:inMode:dequeue:\0'),),'capture-hook: sel_registerName internal',complete=lambda:save('internal_selector')),
        Invocation(cache.lookup(OBJC,'_class_getMethodImplementation'),label='capture-hook: class_getMethodImplementation internal',begin=internal_args,complete=lambda:save('internal_implementation')),
    ]
    bridge.callbacks.schedule(Sequence(calls,complete=installed),uc.reg_read(regs.UC_ARM64_REG_PC))


def poll_capture_request(kernel):
    """Clocks only install the genuine AppKit event-entry observer; they do not draw.

    Explicit-clock-test is retained solely for the finite client's known safe
    boundary. Arbitrary clock capture has been measured to recurse on CF locks.
    """
    # A run reloaded after installing its hook, which still holds the old translation.
    if getattr(kernel,'native_capture_event_hook',None) and not getattr(kernel,'native_capture_entry_forgotten',False):forget_translated_entry(kernel)
    if getattr(getattr(kernel,'current',None),'ident',None)!=1:return
    if getattr(kernel,'native_capture_running',False) or getattr(kernel,'native_capture_installing',False):return
    request=request_path()
    if request is None:return
    server=getattr(getattr(kernel,'launchd',None),'windowserver',None)
    if server is None or not any(w.get('ordered') for w in server.windows.values()):return
    now=time.monotonic()
    if now<getattr(kernel,'native_capture_next_poll',0):return
    kernel.native_capture_next_poll=now+1
    if not request.is_file():return
    values=json.loads(request.read_text())
    bridge=getattr(kernel.read,'__self__',None)
    if bridge is None:raise ValueError('Native capture has no guest bridge')
    if values.get('boundary')=='explicit-clock-test':
        from unicorn.arm64_const import UC_ARM64_REG_PC
        start_capture(kernel,request,kernel.machine.reg_read(UC_ARM64_REG_PC),'explicit finite test clock')
    elif not getattr(kernel,'native_capture_event_hook',None):install_event_entry_hook(kernel,bridge)
