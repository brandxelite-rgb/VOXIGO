#!/bin/sh
# Run from any directory. Does not start services that can send messages or charge payment accounts.
set -eu
cd "$(dirname "$0")/.."
python3 -m unittest discover -s tests -v
for js in web/*.js; do node --check "$js"; done
for shell in deploy/*.sh; do sh -n "$shell"; done
if [ "${BRANDX_TEST_BROWSER:-0}" = 1 ]; then
  node tests/qa_browser.cjs
  node tests/browser-smoke.cjs
  node tests/qa_referral_browser.cjs
  node tests/qa_video_browser.cjs
else
  printf '%s\n' 'Browser smoke not requested. Run BRANDX_TEST_BROWSER=1 after installing an approved Chromium and Playwright.'
fi
