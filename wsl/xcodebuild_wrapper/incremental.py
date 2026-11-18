import os
import json
import time

CACHE_FILE = ".build/incremental.json"

def get_mtime(path):
    return os.path.getmtime(path) if os.path.exists(path) else 0

def check_dirty(source_file, target_file):
    if not os.path.exists(target_file):
        return True
    return get_mtime(source_file) > get_mtime(target_file)

def save_cache(cache_data):
    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    with open(CACHE_FILE, 'w') as f:
        json.dump(cache_data, f)
