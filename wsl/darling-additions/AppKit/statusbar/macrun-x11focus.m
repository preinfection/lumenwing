
/* macrun: pointer-crossing record for the status strip (NSStatusItem.m).
 * Included at the end of X11.backend/X11Display.m: the backend is the only
 * part of AppKit that links Xlib, so AppKit calls this dynamically.
 *
 * Under WSLg a click in a Windows app never reaches X, and X focus never
 * changes, but X does get a LeaveNotify when the pointer leaves the app's
 * windows. EnterNotify/LeaveNotify in -postXEvent: call MacrunNoteCrossing
 * (see apply-darling-additions.sh), so the strip can tell when the pointer has
 * been away from an open menu. */
#import <Foundation/NSDate.h>

static int gMacrunPointerInside = 0;
static NSTimeInterval gMacrunLeftAt = 0;

void MacrunNoteCrossing(int entered, int detail) {
    if (detail == NotifyInferior)
        return; /* moving into a child window isn't leaving */
    gMacrunPointerInside = entered;
    if (!entered)
        gMacrunLeftAt = [NSDate timeIntervalSinceReferenceDate];
}

@implementation X11Display (MacrunPointer)

/* -1 while the pointer is inside one of the app's windows; otherwise the time
   it left (seconds since the reference date, 0 if never seen) */
- (double) macrunPointerLeftAt {
    return gMacrunPointerInside ? -1.0 : (double) gMacrunLeftAt;
}

@end
