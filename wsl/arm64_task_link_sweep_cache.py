"""Skip only scans proved unchanged by CPython dictionary notifications.

The normal lazy iterator still decides all releases and observes cascades.
Weak keys and native borrowed dictionary subscriptions retain no guest kernel.
"""
from types import SimpleNamespace
import weakref
from arm64_dict_watch_support import native
Token=native.Token
from arm64_task_link_native_v2 import sweep_iter as _scan

_states=weakref.WeakKeyDictionary()


def sweep_iter(proxies,kernel,owner):
    ports=kernel.ports
    if (type(proxies) is not dict or type(ports) is not dict
            or type(owner).__hash__ is not object.__hash__ or type(owner).__eq__ is not object.__eq__
            or (type(kernel) is not SimpleNamespace and type(kernel).__getattribute__ is not object.__getattribute__)):
        return _scan(proxies,kernel,owner)
    try:state=_states.get(owner)
    except TypeError:return _scan(proxies,kernel,owner)
    if state is not None and state[4][0]:
        state[4][0]-=1
        return _scan(proxies,kernel,owner)
    signature=(id(proxies),id(ports))
    if (state is not None and state[0]==signature and state[1].unchanged
            and state[2].unchanged and state[3].unchanged):
        state[4][1]=min(8,state[4][1]+1)
        return None
    if state is None:
        proxy_watch,port_watch,rights_watch=Token(),Token(),Token()
        activity=[0,0,False] # uncached calls remaining, amortized hits, subscribed layout
    else:
        proxy_watch,port_watch,rights_watch=state[1:4];activity=state[4]
    layout_changed=(state is None or state[0]!=signature or not proxy_watch.unchanged or not port_watch.unchanged)
    if state is None or state[0]!=signature:
        _states[owner]=(signature,proxy_watch,port_watch,rights_watch,activity)
    if layout_changed:
        # Rebuilding N subscriptions is wasted during a proxy creation storm.
        # Require enough hits to amortize it; otherwise retain the ordinary
        # native scan for a bounded window before sampling stability again.
        if activity[2] and activity[1]<8:
            for token in (proxy_watch,port_watch,rights_watch):token.clear()
            activity[:]=[128,0,False]
            return _scan(proxies,kernel,owner)
        activity[1]=0;activity[2]=True
        # Container watches precede collection, so mutations during GC cannot
        # leave an incomplete subscription marked valid. Unrelated port-table
        # keys are ignored; only this link's proxy names can change its scan.
        try:
            if not proxy_watch.reset((proxies,)):return _scan(proxies,kernel,owner)
            if not port_watch.reset_keys(ports,tuple(proxies.values())):return _scan(proxies,kernel,owner)
            rights_watch.reset(())
            current=tuple(ports[name] for name in proxies.values())
            if any(type(port) is not dict for port in current):raise TypeError('Custom port mapping')
            rights_watch.extend(current)
        except (KeyError,RuntimeError,TypeError):
            for token in (proxy_watch,port_watch,rights_watch):token.clear()
            activity[:]=[128,0,False]
            return _scan(proxies,kernel,owner)
    else:
        # A rights counter changed, but its dictionary is still subscribed.
        # Recheck using the ordinary C iterator without rebuilding N watches.
        rights_watch.rearm()
    result=_scan(proxies,kernel,owner)
    if result is not None:
        for token in (proxy_watch,port_watch,rights_watch):token.clear()
    return result
