#!/bin/bash
# A throwaway SessionEnd hook. Usage: hook.sh <name>. It logs a start line,
# starts a background child that logs 7 s later, sleeps 5 s and logs an end
# line, all to "$SESSIONEND_OUT/log.txt". It sends nothing anywhere.
n=$1; L="${SESSIONEND_OUT:?}/log.txt"
ms(){ python3 -c 'import time;print(int(time.time()*1000))'; }
echo "$n start $(ms) tag=${RUNTAG:-none}" >> "$L"
( sleep 7; echo "$n child-end $(ms) tag=${RUNTAG:-none}" >> "$L" ) >/dev/null 2>&1 &
sleep 5
echo "$n end $(ms) tag=${RUNTAG:-none}" >> "$L"
