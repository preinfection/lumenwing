"""Read projected fileMetadata objects (one JSON object per line) or local event rows."""
import json
import sys

ROOT = [0x86079e0d, 0, 4, 0, 0]
CHECKS = ('name', 'fsid', 'directory', 'parent', 'mount', 'file_id')


def inspect(row):
    if not isinstance(row, dict):
        return 'invalid'
    row = row.get('fileMetadata', row)
    if not isinstance(row, dict):
        return 'invalid'
    masks = row.get('masks')
    if not (isinstance(masks, list) and len(masks) == 5 and
            all(type(n) is int and 0 <= n < 2**32 for n in masks) and
            all(type(row.get(k)) is int and row[k] >= 0 for k in ('capacity', 'options', 'error'))):
        return 'invalid'
    if row['error']:
        return 'error '+str(row['error'])
    needed = row.get('needed')
    if type(needed) is not int or needed < 4:
        return 'missing length'
    issues = []
    if row.get('written') != min(needed, row['capacity']) or (
            row.get('truncated') is not (row['capacity'] < needed)):
        issues.append('length discrepancy')
    if row.get('truncated'):
        issues.append('truncated')
    if masks[0] & (1 << 31):
        returned = row.get('returned')
        if not (isinstance(returned, list) and len(returned) == 5 and
                all(type(a) is int and 0 <= a <= b and not a & ~b for a, b in zip(returned, masks))):
            issues.append('invalid returned set')
    if row.get('root') is True and masks in (ROOT, [0x86079e0d, 0, 4, 1, 0]):
        if needed != 148:
            issues.append('unexpected root length')
        if row.get('returned') != ROOT:
            issues.append('mask difference')
        checks = row.get('checks')
        for key in CHECKS:
            if not isinstance(checks, dict) or checks.get(key) is not True:
                issues.append('missing or failed '+key)
        return 'root '+(', '.join(issues) or 'coherent')
    return ', '.join(issues) or 'other request'


if __name__ == '__main__':
    with open(sys.argv[1], encoding='utf8') as source:
        for index, line in enumerate(source, 1):
            try:
                result = inspect(json.loads(line))
            except (ValueError, RecursionError):
                result = 'invalid'
            print(index, result)
