import json
import os

def extract_libswiftcore_gaps():
    path = r'C:\Users\ekfb2\projects\macrun\docs\darling-gap-audit-data.json'
    with open(path, 'r') as f:
        data = json.load(f)

    # Looking for libswiftCore in the audit data
    # The JSON structure might be complex; let's inspect the keys
    # Based on the previous task's output it had a 'next_20_stubs' list.
    # It might be in a 'gap_list' or 'frameworks' field.
    
    # Actually, I'll search for the libswiftCore entry first
    
    found = None
    # Assuming it might be nested in a 'frameworks' or 'gaps' list
    for framework in data.get('frameworks', []):
        if 'libswiftCore' in framework.get('install_name', ''):
            found = framework
            break
            
    if not found:
        print("libswiftCore not found in the main gap list, trying broader search")
        # Let's search all entries if it's not immediately obvious
        for key, val in data.items():
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, dict) and 'libswiftCore' in item.get('install_name', ''):
                        found = item
                        break
        
    if found:
        missing_symbols = found.get('sample_missing_symbols', [])
        print(f"Found {len(missing_symbols)} missing symbols (from sample).")
        # Need the full list of 118. It might be in 'all_missing_symbols'
        full_missing = found.get('missing_symbols', [])
        print(f"Found {len(full_missing)} missing symbols (full list).")
        return full_missing
    else:
        print("Could not find libswiftCore data.")
        return []

if __name__ == "__main__":
    gaps = extract_libswiftcore_gaps()
    # Categorize them - for Phase 1, I need to list them and suggest categorization.
    # The user wants me to categorize them: Concurrency, Collections, SwiftUI, String, Combine, Foundation, Testing.
    print(gaps)
