#!/usr/bin/env bash
#
# Test script for the Camoufox Browser Server.
# Runs the browser actions.
#
# Usage:  ./test_server.sh
#         ./test_server.sh 9000   # custom port

set -uo pipefail

PORT="${1:-8787}"
BASE="http://localhost:${PORT}"
API="${BASE}/v1/actions"
# SERVER_PID=""

# ── Helpers ──────────────────────────────────────────────────────

action() {
    local payload="$1"
    curl -s -X POST "$API" \
        -H 'Content-Type: application/json' \
        -d "$payload"
}

pass=0
fail=0

check() {
    local label="$1"
    local response="$2"
    local success
    success=$(echo "$response" | python3 -c "import sys,json; print(json.load(sys.stdin).get('success',False))" 2>/dev/null || echo "False")

    if [[ "$success" == "True" ]]; then
        echo "  PASS  $label"
        ((pass++))
    else
        echo "  FAIL  $label"
        echo "        $response"
        ((fail++))
    fi
}

check_fail() {
    local label="$1"
    local response="$2"
    local success
    success=$(echo "$response" | python3 -c "import sys,json; print(json.load(sys.stdin).get('success',False))" 2>/dev/null || echo "True")

    if [[ "$success" == "False" ]]; then
        echo "  PASS  $label (expected failure)"
        ((pass++))
    else
        echo "  FAIL  $label (should have failed)"
        echo "        $response"
        ((fail++))
    fi
}

field() {
    local response="$1"
    local path="$2"
    echo "$response" | python3 -c "
import sys, json
data = json.load(sys.stdin)
keys = '$path'.split('.')
for k in keys:
    data = data[k]
print(data)
" 2>/dev/null
}

# ── Test Actions ─────────────────────────────────────────────────

echo "--- Navigation ---"

resp=$(action '{"action":"open","params":{"url":"https://example.com"}}')
check "open https://example.com" "$resp"

resp=$(action '{"action":"get_title","params":{}}')
check "get_title" "$resp"
title=$(field "$resp" "data.title")
echo "        title = $title"

resp=$(action '{"action":"get_url","params":{}}')
check "get_url" "$resp"
url=$(field "$resp" "data.url")
echo "        url = $url"

echo ""
echo "--- Snapshot & Selectors ---"

resp=$(action '{"action":"snapshot","params":{}}')
check "snapshot" "$resp"
count=$(field "$resp" "data.count")
echo "        $count interactive nodes found"

resp=$(action '{"action":"snapshot","params":{"interactive_only":false,"compact":false,"depth":2}}')
check "snapshot (full, depth=2)" "$resp"
count=$(field "$resp" "data.count")
echo "        $count total nodes (depth<=2)"

echo ""
echo "--- Interaction ---"

resp=$(action '{"action":"click","params":{"selector":"@e1"}}')
check "click @e1 (snapshot ref)" "$resp"

resp=$(action '{"action":"get_url","params":{}}')
check "get_url (after click)" "$resp"
url=$(field "$resp" "data.url")
echo "        navigated to: $url"

# Go back to a page with a form to test more actions
resp=$(action '{"action":"open","params":{"url":"https://example.com"}}')
check "open (return to example.com)" "$resp"

resp=$(action '{"action":"is_visible","params":{"selector":"h1"}}')
check "is_visible h1" "$resp"
visible=$(field "$resp" "data.visible")
echo "        h1 visible = $visible"

resp=$(action '{"action":"get_text","params":{"selector":"h1"}}')
check "get_text h1" "$resp"
text=$(field "$resp" "data.text")
echo "        h1 text = $text"

resp=$(action '{"action":"hover","params":{"selector":"a"}}')
check "hover <a>" "$resp"

echo ""
echo "--- Scroll ---"

resp=$(action '{"action":"scroll","params":{"direction":"down","pixels":200}}')
check "scroll down 200px" "$resp"

resp=$(action '{"action":"scroll","params":{"direction":"up"}}')
check "scroll up (default 600px)" "$resp"

echo ""
echo "--- Keyboard ---"

resp=$(action '{"action":"press","params":{"key":"End"}}')
check "press End" "$resp"

resp=$(action '{"action":"press","params":{"key":"Home"}}')
check "press Home" "$resp"

echo ""
echo "--- Screenshot ---"

resp=$(action '{"action":"screenshot","params":{"path":"/tmp/camoufox_test_screenshot.png","full_page":true}}')
check "screenshot (full page, to file)" "$resp"
bytes=$(field "$resp" "data.bytes")
echo "        saved $bytes bytes to /tmp/camoufox_test_screenshot.png"

resp=$(action '{"action":"screenshot","params":{}}')
check "screenshot (base64)" "$resp"
has_b64=$(echo "$resp" | python3 -c "import sys,json; d=json.load(sys.stdin); print('yes' if d.get('data',{}).get('png_base64') else 'no')" 2>/dev/null)
echo "        has base64 data = $has_b64"

echo ""
echo "--- Wait ---"

resp=$(action '{"action":"wait","params":{"ms":500}}')
check "wait 500ms" "$resp"

resp=$(action '{"action":"wait","params":{"selector":"body"}}')
check "wait for selector body" "$resp"

resp=$(action '{"action":"wait","params":{"text":"Example"}}')
check "wait for text 'Example'" "$resp"

echo ""
echo "--- Find ---"

resp=$(action '{"action":"find","params":{"by":"text","value":"Example Domain","find_action":"text"}}')
check "find by text -> get text" "$resp"
found_text=$(field "$resp" "data.data.text")
echo "        found text = $found_text"

echo ""
echo "--- Error Cases ---"

resp=$(action '{"action":"mouse_move","params":{"x":100,"y":100}}')
check_fail "mouse_move (computer_use only)" "$resp"

resp=$(action '{"action":"bogus","params":{}}')
check_fail "unknown action 'bogus'" "$resp"

resp=$(action '{"action":"click","params":{}}')
check_fail "click without selector" "$resp"

resp=$(action '{"action":"open","params":{}}')
check_fail "open without url" "$resp"

echo ""
echo "--- Close ---"

resp=$(action '{"action":"close","params":{}}')
check "close" "$resp"

# ── Summary ──────────────────────────────────────────────────────

echo ""
echo "==================================="
echo "  Results: $pass passed, $fail failed"
echo "==================================="

if [[ $fail -gt 0 ]]; then
    exit 1
fi
