#!/bin/bash
# guest-watch lines between two times, minus known noise. Usage: gw.sh <run> <from HH:MM:SS> <to HH:MM:SS> [max]
cd $1
awk -v a="$2" -v b="$3" '$1>=a && $1<=b' guest-watch.txt \
 | grep -v -E "lsd\.|LaunchServices|bootstrap look-up|failed init|activating|CoreAnalytics|invalid display|SLSTransaction commit with no context|CARenderServer|SLSGetNextEventRecord|HALC_Proxy|Gestures!|Couldn.t %|sandbox check|decode timed out|WMClientWindowManager" \
 | cut -c1-${W:-330} | head -${4:-60}
