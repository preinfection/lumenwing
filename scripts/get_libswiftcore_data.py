import json
import os

def dump_libswiftcore():
    path = r'/mnt/c/Users/ekfb2/projects/macrun/docs/darling-gap-audit-data.json'
    with open(path, 'r') as f:
        data = json.load(f)
    for framework in data['ranked_gaps']:
        if '/usr/lib/swift/libswiftCore.dylib' in framework['install_name']:
            with open('/tmp/libswiftcore_full.json', 'w') as out:
                json.dump(framework, out, indent=2)
            print("Dumped libswiftCore entry to /tmp/libswiftcore_full.json")
            return
    print("Could not find libswiftCore entry")

if __name__ == "__main__":
    dump_libswiftcore()
