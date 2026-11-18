import json

with open(r'C:\Users\ekfb2\projects\macrun\docs\darling-gap-audit-data.json', 'r') as f:
    data = json.load(f)
for framework in data['ranked_gaps']:
    if 'swift' in framework['short_name'].lower():
        print(framework['short_name'], framework['install_name'])
        # Look for the one with 118 missing symbols
        if framework.get('xcode_imports_missing', 0) == 118:
            print("FOUND:", framework['install_name'])
            print(framework.keys())
            # Let's see all keys, maybe it's in a list
            for key in framework.keys():
                if 'symbols' in key.lower():
                    print(f"Key: {key}")
                    print(f"Type: {type(framework[key])}")
            break
