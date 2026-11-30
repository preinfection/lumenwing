"""Helpers for install-ios-runtime.sh. Every step here was run by hand once on 2026-11-29 for iOS 27.2 (24B8117).

  query <build> <apple-root.pem>   Ask Apple's asset server (gdmf.apple.com) for the simulator runtime of that build, the way
                                   Xcode's DVTDownloads does it, and print "<url> <size> <key> <sha1-base64>".
  unpack <decrypted> <out.dmg>     The decrypted archive is an Apple Archive whose main entry is pbzx (chunked XZ); inside is
                                   one Apple Archive file entry, the runtime's disk image. Stream it out without a second copy.
"""
import base64, json, lzma, ssl, struct, sys, time, urllib.request

# From Xcode 27.2's DVTDownloads: the public "Pallas" audience it sends (defaultPublicPallasAudience) and the asset type.
AUDIENCE = '02d8e57e-dd1c-4090-aa50-b4ed2aef0062'
ASSET_TYPE = 'com.apple.MobileAsset.iOSSimulatorRuntime'


def query(build, ca_file):
    body = json.dumps(dict(AssetAudience=AUDIENCE, AssetType=ASSET_TYPE, ClientVersion=2, CertIssuanceDay='2023-12-10',
                           ProductVersion='27.2', BuildVersion='25C56', Platform='macOS', RequestedBuild=build)).encode()
    request = urllib.request.Request('https://gdmf.apple.com/v2/assets', data=body, method='POST',
                                     headers={'Content-Type': 'application/json', 'User-Agent': 'com.apple.MobileAsset/1 CFNetwork Darwin'})
    # gdmf is signed by Apple's own certificate authority, which is not in the usual trust stores. Trust Apple's published root
    # (apple.com/certificateauthority) for this one request instead of turning verification off.
    context = ssl.create_default_context(cafile=ca_file)
    try: reply = urllib.request.urlopen(request, context=context, timeout=60).read().decode()
    except urllib.error.HTTPError as error: reply = error.read().decode()
    payload = reply.split('.')[1]; payload += '=' * (-len(payload) % 4)
    answer = json.loads(base64.urlsafe_b64decode(payload))
    assets = answer.get('Assets') or []
    if not assets: sys.exit(f"Apple returned no asset: {answer.get('Status')} {answer.get('Message')}")
    a = assets[0]
    print(a['__BaseURL'] + a['__RelativePath'], a.get('_DownloadSize', 0), a['ArchiveDecryptionKey'], a.get('_Measurement', ''))


def unpack(source, out):
    f = open(source, 'rb')
    head = f.read(6); assert head[:4] == b'AA01', 'not an Apple Archive'
    f.seek(0)
    # Outer archive: metadata entries; the big "main" entry holds the pbzx stream.
    biggest = None
    while True:
        start = f.tell(); head = f.read(6)
        if len(head) < 6: break
        size = struct.unpack('<H', head[4:])[0]; h = f.read(size - 6)
        i = h.find(b'DATC'); n = struct.unpack_from('<Q', h, i + 4)[0] if i >= 0 else struct.unpack_from('<I', h, h.find(b'DATB') + 4)[0]
        if biggest is None or n > biggest[1]: biggest = (f.tell(), n)
        f.seek(f.tell() + n)
    f.seek(biggest[0]); assert f.read(4) == b'pbzx', 'main entry is not pbzx'; f.read(8)
    end = biggest[0] + biggest[1]; want = None; written = 0; pending = b''; o = open(out, 'wb'); t = time.time()
    while f.tell() < end and (want is None or written < want):
        usize, csize = struct.unpack('>QQ', f.read(16)); data = f.read(csize)
        chunk = lzma.decompress(data) if csize != usize else data
        if want is None:
            pending += chunk
            hsize = struct.unpack_from('<H', pending, 4)[0]; h = pending[6:hsize]
            want = struct.unpack_from('<Q', h, h.index(b'DATC') + 4)[0]; chunk = pending[hsize:]
            p = h.index(b'PATP'); print('image', h[p + 6:p + 6 + struct.unpack_from('<H', h, p + 4)[0]].decode(), want, 'bytes', flush=True)
        take = chunk[:want - written]; o.write(take); written += len(take)
    o.close()
    if written != want: sys.exit(f'image is short: {written} of {want} bytes')
    print('unpacked', written, 'bytes in', round(time.time() - t), 's')


if __name__ == '__main__':
    if sys.argv[1] == 'query': query(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == 'unpack': unpack(sys.argv[2], sys.argv[3])
