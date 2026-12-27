# Sir Tinsel, traced with Sentry Agent Tracing

GitHub issue-triage agent instrumented with Sentry GenAI spans:
`invoke_agent SirTinsel` -> `chat <model>` (token usage) ->
`execute_tool score_issue` (arguments + result) -> `chat <model>` verdict.

## Run

```bash
pip install sentry-sdk
SENTRY_DSN=<your-dsn> LLM_BASE_URL=<openai-compatible-base> \
LLM_API_KEY=<key> LLM_MODEL=<model> python agent.py        # all scenarios
python agent.py 3   # single scenario (own trace); 3 = broken tool call, 4 = fixed
```

Without LLM env vars it runs a clearly-labelled mock model for offline
instrumentation checks only.

## The bug the trace caught

`labels` passed as the string `"bugfix"` instead of `["bugfix"]` makes
`"bug" in labels` a substring test that wrongly matches, inflating the
score from 0 to 30. The malformed argument is visible on the
`execute_tool score_issue` span. Fix: coerce with `list(labels)` at the
boundary.
