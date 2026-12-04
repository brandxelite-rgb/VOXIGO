# Frontend smoke and API contracts

Requirements: repository Python dependencies, Node and Playwright, plus an
installed Chromium executable for the browser run.

```sh
node tests/qa_browser.cjs --api-only
CHROMIUM_PATH=/path/to/chromium node tests/qa_browser.cjs
```

The browser run also uses the Playwright-managed Chromium when neither
`CHROMIUM_PATH` nor `BROWSER` was supplied. Missing browser is an explicit test
failure, not skipped evidence. It starts an ephemeral localhost service, a
temporary database and a synthetic owner token. No provider secrets are read.
The test blocks external website requests and substitutes local fixtures for
the carrier transfer, upstream error, and failed render state.

Coverage includes successful sign-in, a specialist and digital growth report,
format changes, preservation of form inputs through an HTTP 502, rendering the
nested video error, disabling upload-dependent jobs when upload is unavailable, uploading a synthetic PNG and downloading the resized result after a real worker run,
downloading a real source ZIP, exact transfer confirmation, responsive
navigation at 390 px and sign-out. `--api-only` tests the real relevant
HTTP routes and checks the browser fixture data without launching Chromium.
Neither mode is a deployed provider, security, performance, or launch test.
