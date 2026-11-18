"""Show real exported IOSurface BGRA bytes. No HWND exists before a valid frame.

python windows/iosurface_viewer.py --directory C:\\path\\to\\frames
Synthetic fixtures require --allow-synthetic and get an explicit TEST title.
"""
import argparse,ctypes,os,pathlib,sys,time
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from arm64_surface_frames import Reader

def client_to_frame(cx,cy,cw,ch,width,height):
    """A point in the viewer's client area, as a frame point with a top-left origin, by the same fit as draw(). None outside the frame."""
    if width<=0 or height<=0 or cw<=0 or ch<=0:return None
    scale=min(cw/width,ch/height);dw,dh=max(1,int(width*scale)),max(1,int(height*scale))
    left,top=(cw-dw)//2,(ch-dh)//2
    if not (left<=cx<left+dw and top<=cy<top+dh):return None
    return (cx-left)*width/dw,(cy-top)*height/dh

def clamp_to_frame(cx,cy,cw,ch,width,height):
    """As client_to_frame, for a button release outside the frame: the nearest point inside it, so a real app's mouse tracking always sees its mouse-up."""
    scale=min(cw/width,ch/height);dw,dh=max(1,int(width*scale)),max(1,int(height*scale))
    left,top=(cw-dw)//2,(ch-dh)//2
    return min(max(cx-left,0),dw-1)*width/dw,min(max(cy-top,0),dh-1)*height/dh

def next_click_count(previous,now,x,y,interval,slop=4,limit=3):
    """The real click count for a button press: previous is None or (time, x, y, count). Double-click time comes from Windows; the slop is an inference, about Windows's own rectangle."""
    if previous is not None and now-previous[0]<=interval and abs(x-previous[1])<=slop and abs(y-previous[2])<=slop and previous[3]<limit:return previous[3]+1
    return 1

LINES_PER_NOTCH=3 # Windows's usual wheel setting; the Mac's own scroll speed is not modelled.

def wheel_lines(pending,delta):
    """A real wheel change in WHEEL_DELTA units, 120 a notch and less on a fine wheel, as (lines to send, remainder to keep). Up is positive on both systems."""
    total=pending+delta;notches=int(total/120)
    return notches*LINES_PER_NOTCH,total-notches*120

def followed_input(directory,source_token):
    """The input folder of the run this frame came from, read from the follower's own status beside the frames folder, or None. Measured by Claude 1 on r71: a viewer kept the folder it was started with, r70's, while its title said r71, and clicks were lost with no error.
    The frame's source_token begins with the run's process id, and it must be the process the follower names, so a stale frame can't send a click to a newer run, or the reverse. None means no click goes anywhere."""
    import json
    try:status=json.loads((pathlib.Path(directory).parent/'status.json').read_text())
    except (OSError,ValueError):return None
    source=status.get('source') or {};folder=source.get('folder');pid=source.get('pid')
    if not folder or not folder.startswith('/mnt/') or len(folder)<8 or folder[6]!='/' or source_token is None or str(source_token).split(':')[0]!=str(pid):return None
    return folder[5].upper()+':\\'+folder[7:].replace('/','\\')+'\\input'

def write_wheel(directory,sequence,x,y,lines,window,source_token=None,source_epoch=None,input_directory=None):
    """One wheel movement the user made. Written whole, as a click is."""
    import json
    folder=pathlib.Path(input_directory) if input_directory is not None else pathlib.Path(directory)/'input';folder.mkdir(parents=True,exist_ok=True)
    name=f'{time.time_ns():020d}-{sequence:06d}'
    temporary=folder/(name+'.tmp')
    record=dict(event='scroll-wheel',x=x,y=y,lines=lines,window=window,at=time.time())
    if source_token is not None:record['source_token']=source_token
    if source_epoch is not None:record['source_epoch']=source_epoch
    temporary.write_text(json.dumps(record))
    os.replace(temporary,folder/(name+'.json'))

def write_click(directory,sequence,event,x,y,window,source_token=None,source_epoch=None,input_directory=None,clicks=None):
    """One mouse button change the user made, for the runtime to deliver. Written whole, so the runtime never reads half a file."""
    import json
    folder=pathlib.Path(input_directory) if input_directory is not None else pathlib.Path(directory)/'input';folder.mkdir(parents=True,exist_ok=True)
    name=f'{time.time_ns():020d}-{sequence:06d}'
    temporary=folder/(name+'.tmp')
    record=dict(event=event,x=x,y=y,window=window,at=time.time())
    if source_token is not None:record['source_token']=source_token
    if source_epoch is not None:record['source_epoch']=source_epoch
    if clicks is not None:record['clicks']=clicks
    temporary.write_text(json.dumps(record))
    os.replace(temporary,folder/(name+'.json'))

def keyboard_flags(keys):
    """Actual Win32 keyboard snapshot -> CGEventFlags from SDK IOLLEvent.h.
    This carries flags on key records; it does not synthesize flagsChanged."""
    flags=0x10000 if keys[0x14]&1 else 0 # Caps Lock toggle.
    for vk,mask in ((0x10,0x20000),(0x11,0x40000),(0x12,0x80000),(0x5b,0x100000),(0x5c,0x100000)):
        if keys[vk]&0x80:flags|=mask
    return flags

def write_key(directory,sequence,event,vk,scan,chars,window,source_token=None,source_epoch=None,input_directory=None,flags=0):
    """One key change the user made in the viewer (Windows virtual key, scan code, the characters Windows' own ToUnicode
    gives for it). The runtime maps the key to a Mac key code; nothing here invents input. Written whole, like clicks."""
    import json
    folder=pathlib.Path(input_directory) if input_directory is not None else pathlib.Path(directory)/'input';folder.mkdir(parents=True,exist_ok=True)
    name=f'{time.time_ns():020d}-{sequence:06d}'
    temporary=folder/(name+'.tmp')
    record=dict(event=event,vk=vk,scan=scan,chars=chars,window=window,flags=flags,at=time.time())
    if source_token is not None:record['source_token']=source_token
    if source_epoch is not None:record['source_epoch']=source_epoch
    temporary.write_text(json.dumps(record))
    os.replace(temporary,folder/(name+'.json'))

def run(directory,allow_synthetic=False,check_frame=False,send_clicks=False,no_activate=False,send_keys=False,input_directory=None,follows_run=False):
    if os.name!='nt':raise SystemExit('The viewer runs on Windows; the frame reader is portable')
    def input_target(metadata):
        """(folder, may this input be sent). With --input-follows-run, a frame whose run cannot be confirmed sends nothing, and says so."""
        if not follows_run:return input_directory,True
        folder=followed_input(directory,metadata.get('source_token'))
        if folder is None:print('input dropped: the follower does not name the run of this frame',file=sys.stderr,flush=True)
        return folder,folder is not None
    from ctypes import wintypes as w
    user=ctypes.WinDLL('user32',use_last_error=True);gdi=ctypes.WinDLL('gdi32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    LRESULT=ctypes.c_ssize_t;WPARAM=ctypes.c_size_t;LPARAM=ctypes.c_ssize_t
    WNDPROC=ctypes.WINFUNCTYPE(LRESULT,w.HWND,w.UINT,WPARAM,LPARAM)
    class WNDCLASS(ctypes.Structure):
        _fields_=[('style',w.UINT),('lpfnWndProc',WNDPROC),('cbClsExtra',ctypes.c_int),('cbWndExtra',ctypes.c_int),('hInstance',w.HINSTANCE),('hIcon',w.HICON),('hCursor',w.HANDLE),('hbrBackground',w.HBRUSH),('lpszMenuName',w.LPCWSTR),('lpszClassName',w.LPCWSTR)]
    class PAINTSTRUCT(ctypes.Structure):
        _fields_=[('hdc',w.HDC),('fErase',w.BOOL),('rcPaint',w.RECT),('fRestore',w.BOOL),('fIncUpdate',w.BOOL),('rgbReserved',w.BYTE*32)]
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_=[('biSize',w.DWORD),('biWidth',w.LONG),('biHeight',w.LONG),('biPlanes',w.WORD),('biBitCount',w.WORD),('biCompression',w.DWORD),('biSizeImage',w.DWORD),('biXPelsPerMeter',w.LONG),('biYPelsPerMeter',w.LONG),('biClrUsed',w.DWORD),('biClrImportant',w.DWORD)]
    user.DefWindowProcW.argtypes=[w.HWND,w.UINT,WPARAM,LPARAM];user.DefWindowProcW.restype=LRESULT
    user.RegisterClassW.argtypes=[ctypes.POINTER(WNDCLASS)];user.RegisterClassW.restype=w.WORD
    user.CreateWindowExW.argtypes=[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,w.HWND,w.HMENU,w.HINSTANCE,ctypes.c_void_p];user.CreateWindowExW.restype=w.HWND
    user.BeginPaint.argtypes=[w.HWND,ctypes.POINTER(PAINTSTRUCT)];user.BeginPaint.restype=w.HDC
    user.EndPaint.argtypes=[w.HWND,ctypes.POINTER(PAINTSTRUCT)]
    user.GetClientRect.argtypes=[w.HWND,ctypes.POINTER(w.RECT)]
    user.FillRect.argtypes=[w.HDC,ctypes.POINTER(w.RECT),w.HBRUSH]
    user.InvalidateRect.argtypes=[w.HWND,ctypes.POINTER(w.RECT),w.BOOL]
    user.ShowWindow.argtypes=[w.HWND,ctypes.c_int]
    user.SetWindowTextW.argtypes=[w.HWND,w.LPCWSTR]
    user.PeekMessageW.argtypes=[ctypes.POINTER(w.MSG),w.HWND,w.UINT,w.UINT,w.UINT]
    user.TranslateMessage.argtypes=[ctypes.POINTER(w.MSG)]
    user.DispatchMessageW.argtypes=[ctypes.POINTER(w.MSG)];user.DispatchMessageW.restype=LRESULT
    gdi.GetStockObject.argtypes=[ctypes.c_int];gdi.GetStockObject.restype=w.HANDLE
    gdi.StretchDIBits.argtypes=[w.HDC,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_void_p,ctypes.POINTER(BITMAPINFOHEADER),w.UINT,w.DWORD]
    kernel.GetModuleHandleW.argtypes=[w.LPCWSTR];kernel.GetModuleHandleW.restype=w.HMODULE
    state=dict(running=True,frame=None,buffer=None);black=gdi.GetStockObject(4)
    def draw(hdc,frame,buffer,cw,ch):
        rect=w.RECT(0,0,cw,ch);user.FillRect(hdc,ctypes.byref(rect),black)
        m=frame.metadata;width,height=m['width'],m['height']
        scale=min(cw/width,ch/height);dw,dh=max(1,int(width*scale)),max(1,int(height*scale))
        info=BITMAPINFOHEADER(40,m['stride']//4,-height,1,32,0,len(frame.pixels),0,0,0,0)
        result=gdi.StretchDIBits(hdc,(cw-dw)//2,(ch-dh)//2,dw,dh,0,0,width,height,buffer,ctypes.byref(info),0,0x00cc0020)
        if not result or result==-1:raise RuntimeError('Windows StretchDIBits failed')
    def check(frame,buffer):
        gdi.CreateCompatibleDC.argtypes=[w.HDC];gdi.CreateCompatibleDC.restype=w.HDC
        gdi.CreateDIBSection.argtypes=[w.HDC,ctypes.POINTER(BITMAPINFOHEADER),w.UINT,ctypes.POINTER(ctypes.c_void_p),w.HANDLE,w.DWORD];gdi.CreateDIBSection.restype=w.HBITMAP
        gdi.SelectObject.argtypes=[w.HDC,w.HANDLE];gdi.SelectObject.restype=w.HANDLE
        gdi.DeleteObject.argtypes=[w.HANDLE];gdi.DeleteDC.argtypes=[w.HDC]
        width,height=frame.metadata['width'],frame.metadata['height'];dc=gdi.CreateCompatibleDC(None);bits=ctypes.c_void_p()
        info=BITMAPINFOHEADER(40,width,-height,1,32,0,width*height*4,0,0,0,0)
        bitmap=gdi.CreateDIBSection(dc,ctypes.byref(info),0,ctypes.byref(bits),None,0)
        if not dc or not bitmap:raise ctypes.WinError(ctypes.get_last_error())
        previous=gdi.SelectObject(dc,bitmap)
        try:
            draw(dc,frame,buffer,width,height);gdi.GdiFlush()
            actual=ctypes.string_at(bits,width*height*4);stride=frame.metadata['stride']
            for y in range(height):
                for x in range(width):
                    if actual[(y*width+x)*4:(y*width+x)*4+3]!=frame.pixels[y*stride+x*4:y*stride+x*4+3]:
                        raise RuntimeError('Windows pixel blit differs from the exported BGRA bytes')
        finally:gdi.SelectObject(dc,previous);gdi.DeleteObject(bitmap);gdi.DeleteDC(dc)
        print(f"Verified {width}x{height} BGRA pixels through Windows GDI; no window opened.",flush=True)
    @WNDPROC
    def wndproc(hwnd,message,wp,lp):
        if message==2:state['running']=False;user.PostQuitMessage(0);return 0
        if message==5:user.InvalidateRect(hwnd,None,False);return 0
        if send_keys and message in (0x100,0x101,0x104,0x105) and state['frame'] is not None: # WM_KEY/SYSKEY DOWN/UP (opt-in)
            scan=(lp>>16)&0xff;keys=(ctypes.c_ubyte*256)();user.GetKeyboardState(keys);text=ctypes.create_unicode_buffer(8)
            count=user.ToUnicode(ctypes.c_uint(wp),ctypes.c_uint(scan),keys,text,8,4) # flag 4: leave the keyboard state alone
            state['keys']=state.get('keys',0)+1
            input_directory_now,allowed=input_target(state['frame'].metadata)
            if not allowed:return 0
            write_key(directory,state['keys'],'key-down' if message in (0x100,0x104) else 'key-up',int(wp),int(scan),text.value[:count] if count>0 else '',state['frame'].metadata['window_id'],state['frame'].metadata.get('source_token'),state['frame'].metadata.get('source_epoch'),input_directory_now,flags=keyboard_flags(keys))
            return 0
        if send_clicks and message==0x20a and state['frame'] is not None: # WM_MOUSEWHEEL, whose point is in screen coordinates
            rect=w.RECT();user.GetClientRect(hwnd,ctypes.byref(rect));m=state['frame'].metadata
            where=w.POINT(ctypes.c_short(lp&0xffff).value,ctypes.c_short((lp>>16)&0xffff).value);user.ScreenToClient(hwnd,ctypes.byref(where))
            point=client_to_frame(where.x,where.y,rect.right,rect.bottom,m['width'],m['height'])
            lines,state['wheel']=wheel_lines(state.get('wheel',0),ctypes.c_short((wp>>16)&0xffff).value)
            if point is not None and lines:
                state['clicks']=state.get('clicks',0)+1
                input_directory_now,allowed=input_target(m)
                if not allowed:return 0
                write_wheel(directory,state['clicks'],point[0],point[1],lines,m['window_id'],m.get('source_token'),m.get('source_epoch'),input_directory_now)
            return 0
        if send_clicks and message in (0x200,0x201,0x202) and state['frame'] is not None: # WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP
            rect=w.RECT();user.GetClientRect(hwnd,ctypes.byref(rect));m=state['frame'].metadata
            cx=ctypes.c_short(lp&0xffff).value;cy=ctypes.c_short((lp>>16)&0xffff).value
            point=client_to_frame(cx,cy,rect.right,rect.bottom,m['width'],m['height'])
            if message==0x202 and point is None and state.get('held'):point=clamp_to_frame(cx,cy,rect.right,rect.bottom,m['width'],m['height'])
            if point is None:return 0
            now=time.monotonic();extra=None
            if message==0x200:
                if point==state.get('last_point') or now-state.get('last_move',0)<0.05:return 0 # Windows repeats a resting pointer; 20 a second is enough for hover and drag.
                state['last_move']=now;state['last_point']=point
                event='left-dragged' if wp&1 else 'mouse-moved' # MK_LBUTTON
            elif message==0x201:
                extra=next_click_count(state.get('press'),now,point[0],point[1],user.GetDoubleClickTime()/1000)
                state['press']=(now,point[0],point[1],extra);state['held']=True;user.SetCapture(hwnd);event='left-down'
            else:
                extra=state['press'][3] if state.get('press') else 1
                state['held']=False;user.ReleaseCapture();event='left-up'
            state['clicks']=state.get('clicks',0)+1
            input_directory_now,allowed=input_target(m)
            if not allowed:return 0
            write_click(directory,state['clicks'],event,point[0],point[1],m['window_id'],m.get('source_token'),m.get('source_epoch'),input_directory_now,clicks=extra)
            return 0
        if message==15:
            paint=PAINTSTRUCT();hdc=user.BeginPaint(hwnd,ctypes.byref(paint));rect=w.RECT();user.GetClientRect(hwnd,ctypes.byref(rect))
            user.FillRect(hdc,ctypes.byref(rect),black)
            frame=state['frame']
            if frame is not None:
                draw(hdc,frame,state['buffer'],rect.right,rect.bottom)
            user.EndPaint(hwnd,ctypes.byref(paint));return 0
        return user.DefWindowProcW(hwnd,message,wp,lp)
    instance=kernel.GetModuleHandleW(None);class_name='macrunIOSurfaceViewer'
    cls=WNDCLASS(0,wndproc,0,0,instance,None,None,black,None,class_name)
    if not user.RegisterClassW(ctypes.byref(cls)):raise ctypes.WinError(ctypes.get_last_error())
    reader=Reader(directory,allow_synthetic);hwnd=None;last_error=None
    print('Waiting for a valid frame; no viewer window will open before one arrives.',flush=True)
    while state['running']:
        try:frame=reader.poll()
        except (OSError,ValueError) as error:
            if str(error)!=last_error:print(str(error),file=sys.stderr,flush=True);last_error=str(error)
            frame=None
        if frame is not None:
            state['frame']=frame;state['buffer']=ctypes.create_string_buffer(frame.pixels)
            if check_frame:check(frame,state['buffer']);return
            m=frame.metadata;label='SYNTHETIC TEST ONLY' if m['source']=='synthetic' else pathlib.PurePosixPath(m.get('guest_executable','guest')).name
            title=f"{'CLICKS ON - ' if send_clicks else ''}macrun: {label} | surface {m['surface_id']} | window {m['window_id']}"
            if hwnd is None:
                hwnd=user.CreateWindowExW(0,class_name,title,0x00cf0000,0x80000000,0x80000000,min(m['width'],1280)+16,min(m['height'],800)+39,None,None,instance,None)
                if not hwnd:raise ctypes.WinError(ctypes.get_last_error())
                user.ShowWindow(hwnd,4 if no_activate else 5) # SW_SHOWNOACTIVATE for a viewer beside other work.
            user.SetWindowTextW(hwnd,title);user.InvalidateRect(hwnd,None,False)
        msg=w.MSG()
        while user.PeekMessageW(ctypes.byref(msg),None,0,0,1):
            if msg.message==18:state['running']=False;break
            user.TranslateMessage(ctypes.byref(msg));user.DispatchMessageW(ctypes.byref(msg))
        time.sleep(1/30)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--directory',required=True);parser.add_argument('--allow-synthetic',action='store_true');parser.add_argument('--send-clicks',action='store_true',help='write mouse button changes to <directory>/input for the runtime; off by default');parser.add_argument('--check-frame',action='store_true',help='verify GDI pixel blit without opening a window, then exit')
    parser.add_argument('--no-activate',action='store_true',help='show the viewer without taking focus from other work')
    parser.add_argument('--send-keys',action='store_true',help='write key changes to <directory>/input for the runtime; off by default')
    parser.add_argument('--input-directory',help='exact source runtime MACRUN_INPUT_DIR folder; default <directory>/input; does not enable input')
    parser.add_argument('--input-follows-run',action='store_true',help='send input to the run the frame came from, by the follower; nothing is sent when that cannot be confirmed. Does not enable input')
    args=parser.parse_args();run(args.directory,args.allow_synthetic,args.check_frame,args.send_clicks,args.no_activate,args.send_keys,args.input_directory,args.input_follows_run)
