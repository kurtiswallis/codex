#!/bin/zsh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IMPORTER="$SCRIPT_DIR/comm100_kb_importer.py"
ARTICLES_FILE="/Users/kurtiswallis/Documents/New project/bethaven articles.json"
CATEGORIES_FILE="$SCRIPT_DIR/comm100_categories.suggested.json"
DASH_DOMAIN="dash11.comm100.io"
API_DOMAIN="api11.comm100.io"
SITE_ID="10100207"
KB_NAME="Demo KB"

clear
echo "Comm100 KB Import"
echo
echo "This will use:"
echo "  Articles:   $ARTICLES_FILE"
echo "  Categories: $CATEGORIES_FILE"
echo "  Target KB:  $KB_NAME"
echo "  Site ID:    $SITE_ID"
echo "  Dash:       $DASH_DOMAIN"
echo "  API:        $API_DOMAIN"
echo

if [[ ! -f "$IMPORTER" ]]; then
  echo "Importer script not found: $IMPORTER"
  read -r "?Press Enter to close..."
  exit 1
fi

if [[ ! -f "$ARTICLES_FILE" ]]; then
  echo "Articles file not found: $ARTICLES_FILE"
  read -r "?Press Enter to close..."
  exit 1
fi

if [[ ! -f "$CATEGORIES_FILE" ]]; then
  echo "Categories file not found: $CATEGORIES_FILE"
  read -r "?Press Enter to close..."
  exit 1
fi

echo "Choose an option:"
echo "  1) Dry run only (safe test, creates nothing in Comm100)"
echo "  2) Real import (creates Demo KB, categories, and articles)"
echo "  3) Diagnose existing Demo KB (read-only)"
echo
read -r "?Enter 1, 2, or 3: " MODE

echo
echo "Paste your Comm100 access token."
echo "Nothing will be saved to disk by this launcher."
read -rs "?Access token: " COMM100_ACCESS_TOKEN
echo

if [[ -z "$COMM100_ACCESS_TOKEN" ]]; then
  echo "No token entered."
  read -r "?Press Enter to close..."
  exit 1
fi

COMMON_ARGS=(
  "$IMPORTER"
  --articles-file "$ARTICLES_FILE"
  --categories-file "$CATEGORIES_FILE"
  --dash-domain "$DASH_DOMAIN"
  --api-domain "$API_DOMAIN"
  --site-id "$SITE_ID"
  --target-kb-name "$KB_NAME"
)

cd "$SCRIPT_DIR"

if [[ "$MODE" == "1" ]]; then
  echo
  echo "Running dry run..."
  python3 "${COMMON_ARGS[@]}" --dry-run
elif [[ "$MODE" == "2" ]]; then
  echo
  echo "Running real import..."
  python3 "${COMMON_ARGS[@]}" --access-token "$COMM100_ACCESS_TOKEN" --encode-body-base64
elif [[ "$MODE" == "3" ]]; then
  echo
  echo "Running read-only diagnosis..."
  echo
  echo "Knowledge Bases:"
  curl -sS \
    -H "Authorization: Bearer $COMM100_ACCESS_TOKEN" \
    "https://$API_DOMAIN/v4/kb/knowledgeBases" | python3 -m json.tool
  echo
  echo "Categories for Demo KB (if any):"
  python3 - <<PY
import json
import subprocess
import sys
from urllib import request

api_domain = "$API_DOMAIN"
token = """$COMM100_ACCESS_TOKEN"""
kb_name = "$KB_NAME"

req = request.Request(
    f"https://{api_domain}/v4/kb/knowledgeBases",
    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
)
with request.urlopen(req) as resp:
    kbs = json.load(resp)

target = next((kb for kb in kbs if kb.get("name") == kb_name), None)
if not target:
    print(json.dumps({"message": f"KB named {kb_name!r} was not found."}, indent=2))
    sys.exit(0)

print(json.dumps({"targetKb": target}, indent=2))

req2 = request.Request(
    f"https://{api_domain}/v4/kb/categories?kbId={target['id']}",
    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
)
with request.urlopen(req2) as resp:
    categories = json.load(resp)

print(json.dumps({"categories": categories}, indent=2))
PY
else
  echo "Invalid selection: $MODE"
  read -r "?Press Enter to close..."
  exit 1
fi

unset COMM100_ACCESS_TOKEN

echo
echo "Finished."
echo "If the import succeeded, see:"
echo "  $SCRIPT_DIR/comm100_import_result.json"
echo
read -r "?Press Enter to close..."
