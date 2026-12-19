#!/bin/bash
# Run the whole SessionEnd timing matrix: four ways to end a session, each
# twice, with the budget variable unset and at 10000. Usage: matrix.sh [out-dir].
# The log lands in <out-dir>/log.txt. See ../sessionend-timing.md.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
export SESSIONEND_OUT="${1:-$(mktemp -d)}"
mkdir -p "$SESSIONEND_OUT/proj"
# The hooks inherit SESSIONEND_OUT from claude's environment. json.dumps and
# shlex.quote keep a path with quotes or spaces intact.
python3 - "$here/hook.sh" "$SESSIONEND_OUT/hooks-settings.json" <<'PY'
import json, shlex, sys
hook, out = sys.argv[1], sys.argv[2]
hooks = [{"type": "command", "command": f"{shlex.quote(hook)} async", "async": True},
         {"type": "command", "command": f"{shlex.quote(hook)} sync"}]
with open(out, "w") as f:
    json.dump({"hooks": {"SessionEnd": [{"hooks": hooks}]}}, f)
PY
for env in env0 env10; do for m in exit sighup ptyclose p; do for r in a b; do
  python3 "$here/drive.py" "$m" "$m-$r-$env"; sleep 10
done; done; done
echo DONE >> "$SESSIONEND_OUT/log.txt"
echo "log: $SESSIONEND_OUT/log.txt"
