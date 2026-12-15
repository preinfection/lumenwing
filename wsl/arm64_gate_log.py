"""Opt-in (LUMENWING_EXEC_TIMING): what a suspended guest was asked while its launch gate was shut.

One row per release goes to the existing exec timing file: how long the gate was held, and for each
kind of request how many came, the seconds spent answering, and when the first and last arrived,
counted from the start of the hold. No address, path or data is kept.
"""
import os
import time

WORDS = {word.encode(): word for word in ('pid', 'attach', 'suspend', 'resume', 'threads')}


def kind(command):
    if command in WORDS: return WORDS[command]
    if command[:7] == b'images:': return 'images'
    return {(b'M', 17): 'read', (b'W', 13): 'breakpoint'}.get((command[:1], len(command)),
                                                          'thread' if command[:1] == b't' else 'task')


class GateLog:
    def __init__(self, process):
        self.process = process; self.start = time.monotonic(); self.rows = {}

    def answered(self, command, began):
        now = time.monotonic()
        row = self.rows.setdefault(kind(command), dict(count=0, seconds=0.0, first=round(began - self.start, 3)))
        row['count'] += 1; row['seconds'] += now - began; row['last'] = round(began - self.start, 3)

    def released(self):
        from arm64_process import _exec_timing
        path = self.process.transitions[-1]['path'] if self.process.transitions else ''
        _exec_timing('launch_gate', path, held=round(time.monotonic() - self.start, 3), requests=self.rows)


def start(process):
    return GateLog(process) if os.environ.get('LUMENWING_EXEC_TIMING') else None
