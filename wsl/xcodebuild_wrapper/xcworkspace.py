import xml.etree.ElementTree as ET
import os

def parse_xcworkspace(path):
    if not os.path.exists(path):
        return None
    # xcworkspace is XML, contains references to projects
    tree = ET.parse(path)
    root = tree.getroot()
    projects = []
    for file_ref in root.findall('.//FileRef'):
        location = file_ref.get('location')
        if location and location.startswith('group:'):
            projects.append(location.replace('group:', ''))
    return projects
