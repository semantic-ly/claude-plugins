#!/bin/bash
# Run the whole SessionEnd timing matrix: four ways to end a session, each
# twice, with the budget variable unset and at 10000. Usage: matrix.sh [out-dir].
# The log lands in <out-dir>/log.txt. See ../sessionend-timing.md.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
export SESSIONEND_OUT="${1:-$(mktemp -d)}"
mkdir -p "$SESSIONEND_OUT/proj"
cat > "$SESSIONEND_OUT/hooks-settings.json" <<JSON
{"hooks":{"SessionEnd":[{"hooks":[
{"type":"command","command":"SESSIONEND_OUT='$SESSIONEND_OUT' '$here/hook.sh' async","async":true},
{"type":"command","command":"SESSIONEND_OUT='$SESSIONEND_OUT' '$here/hook.sh' sync"}
]}]}}
JSON
for env in env0 env10; do for m in exit sighup ptyclose p; do for r in a b; do
  python3 "$here/drive.py" "$m" "$m-$r-$env"; sleep 10
done; done; done
echo DONE >> "$SESSIONEND_OUT/log.txt"
echo "log: $SESSIONEND_OUT/log.txt"
