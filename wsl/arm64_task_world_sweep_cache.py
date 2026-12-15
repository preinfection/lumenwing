"""A read-only negative proof for all of one world's task-link sweeps."""
from arm64_dict_watch_support import native
Group,Token,all_held=native.Group,native.Token,native.all_held


class SweepCache:
    def __init__(self):
        self.layout=Token();self.ports=Token();self.rights=Token()
        self.guard=Group(self.layout,self.ports,self.rights)
        self.signature=None;self.backoff=0;self.hits=0;self.subscribed=False

    def invalidate(self):
        for token in (self.layout,self.ports,self.rights):token.clear()
        self.signature=None

    def close(self):
        self.invalidate();self.backoff=0;self.hits=0;self.subscribed=False

    def prepare(self,links,ports):
        if self.backoff:
            self.backoff-=1;return None
        if type(ports) is not dict:return None
        signature=(id(ports),tuple(links))
        if self.signature==signature and self.guard.unchanged:
            self.hits=min(8,self.hits+1);return self.guard
        changed=(self.signature!=signature or not self.layout.unchanged or not self.ports.unchanged)
        if changed:
            if self.subscribed and self.hits<8:
                self.invalidate();self.backoff=128;self.subscribed=False;self.hits=0
                return None
            self.signature=signature;self.hits=0;self.subscribed=True
            try:
                # Instance dictionaries catch replacement of link.proxies as
                # well as changes in the watched proxy dictionaries themselves.
                self.layout.reset_attributes(tuple(vars(link) for link in links))
                proxies=tuple(link.proxies for link in links)
                if any(type(items) is not dict for items in proxies):raise TypeError('Custom proxies')
                self.layout.extend(proxies)
                names=tuple(name for items in proxies for name in items.values())
                self.ports.reset_keys(ports,names)
                self.rights.reset(())
                current=tuple(ports[name] for name in names)
                if any(type(port) is not dict for port in current):raise TypeError('Custom ports')
                self.rights.extend(current)
            except (AttributeError,KeyError,RuntimeError,TypeError):
                self.invalidate();self.backoff=128;return None
        else:
            if self.subscribed and self.hits<8:
                self.invalidate();self.backoff=128;self.subscribed=False;self.hits=0
                return None
            self.rights.rearm()
        if all_held(links,ports) and self.guard.unchanged:
            self.hits=0;return self.guard
        # No release is performed here. The original ordered per-link sweep
        # handles zero counts, notifications and cascades unchanged.
        self.invalidate();self.backoff=128;self.subscribed=False
        return None
