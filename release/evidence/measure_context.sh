#!/bin/bash
# K-R2 measurement: Claude Code's own context breakdown, no model call (a get_context_usage control request, no user turn;
# a dead proxy makes any network call, hence any model call, fail). usage: measure_context.sh <baseline|off|alpha> <default|nosearch> <out.json>
# Needs: $S scratch with lab/, mcp_<cfg>.json (stdio stand-ins serving the rendered tool lists), shim/; $B = the pinned claude binary (2.1.335).
set -e
S=${S:?}; K=${K:?}; B=${B:?}; cfg=$1; ts=$2; out=$3
extra=(); dir=$S/lab; home=$S/home
if [ "$cfg" = baseline ]; then dir=$S/empty; home=$S/home0; mcp=$S/mcp_none.json; else extra=(--plugin-dir "$K"); mcp=$S/mcp_$cfg.json; fi
[ "$ts" = nosearch ] && export TS_ENV=ENABLE_TOOL_SEARCH=false || export TS_ENV=X=1
cd "$dir"
(echo '{"type":"control_request","request_id":"r1","request":{"subtype":"get_context_usage"}}'; sleep 10) | env -i PATH="$S/shim:/usr/bin:/bin:/opt/homebrew/bin" HOME=$home PYTHONPATH=$K CLAUDE_PLUGIN_DATA=$S/data \
  HTTPS_PROXY=http://127.0.0.1:9 HTTP_PROXY=http://127.0.0.1:9 ALL_PROXY=http://127.0.0.1:9 ENABLE_CLAUDEAI_MCP_SERVERS=false DISABLE_AUTOUPDATER=1 $TS_ENV \
  timeout 60 "$B" -p --input-format stream-json --output-format stream-json --verbose --model claude-sonnet-5-5 "${extra[@]}" --mcp-config $mcp --strict-mcp-config 2>/dev/null \
  | python3 -c "
import sys,json
for l in sys.stdin:
    if l.startswith('{\"type\":\"control_response'):
        r=json.loads(l)['response']['response']; r.pop('gridRows',None); json.dump(r,open('$out','w'),indent=1); break
else: sys.exit('no control response')
"
