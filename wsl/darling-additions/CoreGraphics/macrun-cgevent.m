/*
 * macrun: CGEvent flag accessors and event-source state queries for Cocotron's
 * CoreGraphics in Darling. Included at the end of CGEventSource.m so it can see
 * that file's per-state modifier table (g_sourceStates).
 */
#import "CGEventObjC.h"

CGEventFlags CGEventGetFlags(CGEventRef event)
{
	if (!event)
		return 0;
	return ((CGEvent*) event).flags;
}

void CGEventSetFlags(CGEventRef event, CGEventFlags flags)
{
	if (event)
		((CGEvent*) event).flags = flags;
}

/* Modifier keys can be answered from the tracked modifier flags; Darling has no
   global key matrix for the other keys, so they read as "up". */
bool CGEventSourceKeyState(CGEventSourceStateID stateID, CGKeyCode key)
{
	if (stateID < -1 || stateID > 1)
		return false;
	CGEventFlags flags = g_sourceStates[stateID + 1];
	switch (key) {
	case 0x38: case 0x3C: return (flags & kCGEventFlagMaskShift) != 0;      /* shift */
	case 0x3B: case 0x3E: return (flags & kCGEventFlagMaskControl) != 0;    /* control */
	case 0x3A: case 0x3D: return (flags & kCGEventFlagMaskAlternate) != 0;  /* option */
	case 0x37: case 0x36: return (flags & kCGEventFlagMaskCommand) != 0;    /* command */
	case 0x39:            return (flags & kCGEventFlagMaskAlphaShift) != 0; /* caps lock */
	case 0x3F:            return (flags & kCGEventFlagMaskSecondaryFn) != 0;/* fn */
	}
	return false;
}

bool CGEventSourceButtonState(CGEventSourceStateID stateID, CGMouseButton button)
{
	return false;
}

/* There is no system-wide input clock under Darling. Report the user as active
   (0 s idle) so apps that act on idleness (auto-away, keep-awake timers) don't
   decide the user has left. */
CFTimeInterval CGEventSourceSecondsSinceLastEventType(CGEventSourceStateID stateID, CGEventType eventType)
{
	return 0.0;
}

uint32_t CGEventSourceCounterForEventType(CGEventSourceStateID stateID, CGEventType eventType)
{
	return 0;
}
