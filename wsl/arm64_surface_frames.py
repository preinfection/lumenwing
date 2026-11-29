"""Version1 atomic frame-file transport; stdlib only, shared with Windows viewer."""
import json,os,pathlib,time
from dataclasses import dataclass

MAX_BYTES=64*1024*1024

@dataclass
class Frame:
    metadata:dict
    pixels:bytes

def frame_record(metadata,pixels):
    name=f"frame-{metadata['surface_id']}-{time.monotonic_ns()}.bgra"
    header=dict(metadata,version=1,frame=name)
    validate(header)
    if len(pixels)!=header['stride']*header['height']:raise ValueError('Frame byte count differs from stride times height')
    return Frame(header,pixels)

def write_frame(directory,metadata,pixels):
    root=pathlib.Path(directory).resolve();root.mkdir(parents=True,exist_ok=True)
    header=frame_record(metadata,pixels).metadata
    name=header['frame']
    temporary=root/(name+'.tmp');temporary.write_bytes(pixels);os.replace(temporary,root/name)
    temporary=root/'current.json.tmp';temporary.write_text(json.dumps(header,separators=(',',':')),encoding='utf-8')
    # Windows readers can briefly open the old metadata without delete sharing.
    # Keep the old complete frame available while retrying the atomic switch.
    for attempt in range(25):
        try:os.replace(temporary,root/'current.json');break
        except PermissionError:
            if attempt==24:raise
            time.sleep(.01)
    return root/'current.json',name

def validate(header):
    if not isinstance(header,dict):raise ValueError('Frame metadata must be an object')
    if header.get('version')!=1 or header.get('source') not in ('guest','synthetic'):raise ValueError('Unknown frame version or source')
    if header.get('pixel_format')!='BGRA':raise ValueError('Viewer supports BGRA32 frames only')
    width,height,stride=(header.get(k) for k in ('width','height','stride'))
    if not all(type(x) is int for x in (width,height,stride)) or not 0<width<=16384 or not 0<height<=16384:
        raise ValueError('Invalid frame dimensions')
    if stride<width*4 or stride%4 or stride*height>MAX_BYTES:raise ValueError('Invalid frame stride or byte budget')
    name=header.get('frame','')
    if not isinstance(name,str) or not name.startswith('frame-') or not name.endswith('.bgra') or pathlib.Path(name).name!=name or '/' in name or '\\' in name:
        raise ValueError('Frame file must be a local frame-*.bgra basename')
    if type(header.get('sequence')) is not int or header['sequence']<1:raise ValueError('Invalid frame sequence')
    if any(type(header.get(k)) is not int or header[k]<1 for k in ('surface_id','window_id')):
        raise ValueError('Frame requires positive surface and window ids')
    if not isinstance(header.get('guest_executable',''),str):raise ValueError('Invalid guest executable')

class Reader:
    def __init__(self,directory,allow_synthetic=False):
        self.root=pathlib.Path(directory).resolve();self.allow_synthetic=allow_synthetic;self.current=None
    def poll(self):
        try:raw=(self.root/'current.json').read_bytes()
        except FileNotFoundError:return None
        if len(raw)>16384:raise ValueError('Frame metadata exceeds16KiB')
        header=json.loads(raw);validate(header)
        if header['source']=='synthetic' and not self.allow_synthetic:
            raise ValueError('Synthetic frame rejected; use --allow-synthetic only for labelled viewer tests')
        key=(header['frame'],header['sequence'])
        if key==self.current:return None
        path=self.root/header['frame']
        if path.resolve().parent!=self.root:raise ValueError('Frame path leaves its directory')
        expected=header['stride']*header['height']
        if path.stat().st_size!=expected:raise ValueError('Frame file length differs from metadata')
        pixels=path.read_bytes()
        if len(pixels)!=expected:raise ValueError('Frame file changed while reading')
        self.current=key;return Frame(header,pixels)
