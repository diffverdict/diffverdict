.PHONY: test corpus benchmark backtest serve mcp skill plugin-check docker-build docker-run docker-benchmark

test:            ## run unit + regression tests
	python3 -m unittest discover -s tests -v

corpus:          ## regenerate the mock PR corpus
	cd benchmark && python3 build_train.py && python3 build_holdout.py && python3 build_holdout2.py && python3 build_holdout3.py

benchmark:       ## score the engine against the corpus
	python3 -m diffverdict benchmark

backtest:        ## replay real GitHub PRs + security advisories (needs `gh auth login`)
	python3 -m diffverdict backtest --repo pallets/flask --repo expressjs/express --limit 100 --save benchmark/backtest/public.json
	python3 -m diffverdict backtest --advisories pip,npm,go,maven,composer,rubygems --limit 25 --save benchmark/backtest/advisories.json

serve:           ## web UI on http://localhost:8080
	python3 -m diffverdict serve --port 8080

mcp:             ## MCP server on stdio (for MCP clients)
	python3 -m diffverdict mcp

skill:           ## build dist/diffverdict-skill.zip for claude.ai
	python3 integrations/claude-ai-skill/build.py

plugin-check:    ## validate the Claude Code plugin + marketplace manifests
	claude plugin validate .

docker-build:
	docker build -t diffverdict:latest .

docker-run: docker-build
	docker run --rm -p 8090:8080 --name diffverdict diffverdict:latest

docker-benchmark: docker-build
	docker run --rm diffverdict:latest benchmark
