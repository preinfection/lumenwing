"""C-level CFPreferences shim."""
import os
from pathlib import Path
from nsuserdefaults_shim import standard_defaults

def CFPreferencesCopyValue(key, applicationID, userName, hostName):
    # For now, ignore user/host and delegate to standard_defaults
    # Ensure standard_defaults is initialized with correct path
    if not standard_defaults.plist_dir.exists():
        standard_defaults.plist_dir = Path(__file__).resolve().parent / "fixtures" / "preferences"
    return standard_defaults.objectForKey(key)

def CFPreferencesSetValue(key, value, applicationID, userName, hostName):
    # Stub: Persistence
    pass

def CFPreferencesAppSynchronize(applicationID):
    return True
