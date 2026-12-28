# Contributing

Pick a milestone issue and describe the user outcome, migration impact and failure cases in your PR. Outside contributors open pull requests; the maintainer may commit to main. Submit only work you can contribute under AGPL-3.0-only. No CLA. Use generated fixtures and scrub logs and screenshots.

Use Python 3.14 and Node 26. From the repository root run

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
cd web
npm ci
npx playwright install chromium
cd ..
sh scripts/check.sh
```

For local development build with npm run build in web, then run python -m uvicorn server.main:app from the root. Use a disposable library/ directory. See README for runtime settings.

CI uses Node 24 for browser checks and Node 26 for the container builder. Run Go 1.26+ tests with `cd agent && go vet ./... && go test -race ./...`. From the root, `sh scripts/build-agent.sh /tmp/retroharbor-build` creates static Linux binaries in a new output directory. See deploy/relay/README.md for the full isolated network test.
