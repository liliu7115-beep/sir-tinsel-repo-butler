# 🎄 Sir Tinsel, the Repo Butler 🎅

A personal GitHub-triage agent built for **Fly.io Hack-mas 2026** (Dec 26 – Jan 1).
He lives on a **Sprite**, wears the world's ugliest sweater, and reads your
GitHub issues and pull requests through a **Sprites connector** — so the GitHub
OAuth token never enters the Sprite. No `Authorization` header is ever sent by
this code; the Sprites gateway identifies the calling Sprite and attaches the
stored credential itself.

## What he does

- Fetches open issues + PRs for any `owner/repo` through the connector gateway
  (`/repos/{owner}/{repo}/issues` and `/pulls`).
- Classifies each item (security / bug / feature / question / docs / chore / PR)
  with transparent rules — every score shows the reasons behind it.
- Ranks what needs a human first: security and stale, much-discussed threads
  float up; draft PRs sink.
- **Remembers** the last run on the Sprite's disk and reports what is new and
  what got closed since he last visited.
- Can post the digest back as a GitHub issue (write through the same connector,
  only when `ALLOW_WRITE=1` and you confirm).
- Re-triages `WATCH_REPO` every 6 hours on his own.
- Zero model spend: the brain is deterministic rules, not an LLM call.

## Run it on a Sprite

1. In the Fly dashboard, open your organization → **Connectors** → **Add
   connection** → **GitHub**, and approve the OAuth consent.
2. Open the connector's detail page → **Access Configuration**: grant access to
   your Sprite (name prefix or labels) and **Save**. Connectors are
   deny-by-default; skipping this leaves the agent locked out.
3. Create the Sprite and copy this folder in:

   ```sh
   fly sprites create sir-tinsel --skip-console --idle-timeout 10m
   fly sprites exec -s sir-tinsel -- mkdir -p /home/sprite/sir-tinsel
   # copy agent.py in (scp / fly sprites cp / your preferred route)
   ```

4. Inside the Sprite, verify the connector and register the service:

   ```sh
   sprite-env connectors find github        # expect match: connected
   cd /home/sprite/sir-tinsel
   WATCH_REPO=owner/repo ALLOW_WRITE=1 \
     sprite-env service register http --port 8080 -- python3 agent.py
   ```

   The agent discovers the gateway URL itself via
   `sprite-env connectors find github` (Sprites 2:
   `http://sprite.internal/v1/gateway/github/<connection_id>`, Sprites 1:
   `https://api.sprites.dev/v1/gateway/github/<connection_id>`), so nothing
   provider-specific is hard-coded.

5. Open the Sprite URL, type a repo, press **🎁 Triage my repo**.

## Run it locally (tests / demo without a Sprite)

```sh
python3 -m unittest discover -s tests -v   # mock gateway, asserts no Auth header
PORT=8080 python3 agent.py                 # UI works; connector shows "unknown"
```

For a local end-to-end run against a gateway-shaped endpoint, set
`GITHUB_GATEWAY_BASE_URL` to that endpoint's base URL.

## Environment

| Variable | Meaning |
|---|---|
| `PORT` | HTTP port (default `8080`) |
| `WATCH_REPO` | Repo re-triaged every 6 hours, prefilled in the UI |
| `ALLOW_WRITE` | `1` enables posting the digest issue (still needs UI confirm) |
| `STATE_FILE` | Where run-to-run memory lives (default `state.json`) |
| `GITHUB_GATEWAY_BASE_URL` | Explicit gateway override (tests/local) |

## Why the sweater

Hack-mas has an Ugliest Sweater Award. Sir Tinsel is applying. The blinking
lights, Comic Sans, marquee and ridge borders are load-bearing.
