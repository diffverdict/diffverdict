#!/bin/sh
# Commands:
#   demo   (default) run tests + the demo suite with good/flaky/bad agents, then serve reports on :8000
#   test   run the unit and end-to-end tests
#   serve  serve whatever is in /app/runs on :8000
#   diffverdict ...  run DiffVerdict instead
#   anything else is passed to the agenteval CLI, e.g.  docker run ... graders
set -e
cd /app

serve() {
  python3 docker/agenteval/make_index.py runs
  echo ""
  echo "Reports: open http://localhost:${PORT:-8000} in your browser (Ctrl+C to stop)"
  exec python3 -m http.server "${PORT:-8000}" --directory runs --bind 0.0.0.0
}

case "${1:-demo}" in
  demo)
    echo "== 1/3 tests =="
    python3 -m unittest discover -s tests
    echo ""
    echo "== 2/3 demo evaluations (6 tasks x 5 trials per agent) =="
    for mode in good flaky bad; do
      DEMO_AGENT_MODE=$mode python3 -m agenteval run examples/agent-eval/suite.json \
        --agent "python3 examples/agent-eval/agents/demo_agent.py" --trials 5 \
        --name "demo-$mode" --out "runs/demo-$mode" \
        --judge command --judge-command "python3 examples/agent-eval/judges/stub_judge.py" | grep -v '^  \['
    done
    echo ""
    echo "== 3/3 regression check (good -> flaky) and cost/quality frontier =="
    python3 -m agenteval compare runs/demo-good/results.json runs/demo-flaky/results.json | tee runs/compare.txt
    python3 -m agenteval frontier runs/demo-good/results.json runs/demo-flaky/results.json runs/demo-bad/results.json \
      | tee runs/frontier.txt
    serve
    ;;
  test)  exec python3 -m unittest discover -s tests -v ;;
  serve) serve ;;
  agenteval) shift; exec python3 -m agenteval "$@" ;;
  diffverdict) shift; exec python3 -m diffverdict "$@" ;;
  *) exec python3 -m agenteval "$@" ;;
esac
