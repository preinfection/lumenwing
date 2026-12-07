"""Keep the known working Python host; omit its console, not its GUI window."""
import json,struct,subprocess,sys
from pathlib import Path
def make_windows_icon(source, destination):
    """Wrap the installed Xcode ICNS PNGs in an ICO directory."""
    data=source.read_bytes()
    if len(data)<8 or data[:4]!=b'icns' or struct.unpack_from('>I',data,4)[0]!=len(data):
        raise ValueError('Invalid installed Xcode icon')
    images={}
    offset=8
    while offset<len(data):
        length,=struct.unpack_from('>I',data,offset+4)
        if length<8 or offset+length>len(data):
            raise ValueError('Truncated installed Xcode icon')
        pixels=data[offset+8:offset+length]
        if len(pixels)>=24 and pixels.startswith(b'\x89PNG\r\n\x1a\n'):
            width,height=struct.unpack_from('>II',pixels,16)
            if width==height and 16<=width<=256:
                images[width]=pixels
        offset+=length
    if not images:
        raise ValueError('The installed Xcode icon contains no compatible PNG image')
    directory=bytearray(struct.pack('<HHH',0,1,len(images)))
    offset=6+16*len(images)
    for length,pixels in sorted(images.items()):
        directory.extend(struct.pack('<BBBBHHII',length%256,length%256,0,0,1,32,len(pixels),offset))
        offset+=len(pixels)
    destination.write_bytes(directory+b''.join(images[length] for length in sorted(images)))


config=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
if config.get('icon_source'):
    source=Path(config['icon_source'])
    icon=source.with_suffix('.ico')
    make_windows_icon(source,icon)
    config['arguments']+=['--window-icon',str(icon)]
with open(config['stdout'],'xb') as stdout,open(config['stderr'],'xb') as stderr:
    child=subprocess.Popen([sys.executable,*config['arguments']],stdin=subprocess.DEVNULL,
        stdout=stdout,stderr=stderr,creationflags=subprocess.CREATE_NO_WINDOW,close_fds=True)
print(child.pid)
