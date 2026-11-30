"""Summarise a launchd request log. Usage: ldlog.py <jsonl> [substring]"""
import json, sys, collections
rows = [json.loads(l) for l in open(sys.argv[1])]
needle = sys.argv[2] if len(sys.argv) > 2 else None
print(len(rows), 'requests')
c = collections.Counter((r['id'], r['request'].get('type') if isinstance(r['request'], dict) else 'x') for r in rows)
print(c.most_common(30))
for r in rows:
    s = json.dumps(r)
    if needle and needle.lower() in s.lower(): print(s[:700])
