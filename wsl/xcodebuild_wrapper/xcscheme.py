import xml.etree.ElementTree as ET
import os

def parse_xcscheme(path):
    if not os.path.exists(path):
        return None
    tree = ET.parse(path)
    root = tree.getroot()
    # Simple extraction of build action targets
    targets = []
    for action in root.findall('.//BuildAction'):
        for entry in action.findall('.//BuildActionEntry'):
            buildable = entry.find('BuildableReference')
            if buildable is not None:
                targets.append(buildable.get('BlueprintName'))
    return targets
