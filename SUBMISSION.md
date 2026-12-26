# Hack-mas submission kit — Sir Tinsel, the Repo Butler

Status 2026-12-26 (Beijing morning; US Dec 26 partner challenge not yet revealed
on fly.io/hackmas — present still wrapped, page crawled 01:38 UTC):
agent built + tested locally; Sprite deployment blocked on Tong logging in to
Fly.io (browser confirmed signed out) and approving the GitHub connector OAuth.
Free-plan $1 credit (registered 2026-12-21 evening) expires ~2026-12-28 —
deploy, record demo and submit before then. No card, no spend.

## Two-sentence description (for the submission form)

Sir Tinsel, the Repo Butler is a personal agent that lives on a Sprite in the
world's ugliest sweater and triages your GitHub issues and PRs through a
Sprites connector — ranking what needs a human first, remembering what changed
since his last visit, and posting a digest issue back, all without the GitHub
token ever entering the Sprite. His brain is transparent rules, not an LLM, so
every score shows its reasons and running him costs no model spend.

## X / Bluesky / LinkedIn / Reddit post draft (tag @flydotio)

🎄 Meet Sir Tinsel, the Repo Butler — my @flydotio Hack-mas agent.
He lives on a Sprite, wears a gloriously ugly sweater, and triages my GitHub
issues & PRs through a Sprites connector, so my token never enters the Sprite.
He ranks what needs a human, remembers what changed, and posts the digest.
Code: <REPO_URL> · Demo: <DEMO_URL>

## Demo script (~60s, screen recording)

1. Open the Sprite URL — blinking lights, marquee, connector status "connected".
2. Type a real repo with open issues/PRs, press "🎁 Triage my repo".
3. Show the ranked table; point at one score's reasons (stale + discussed).
4. Press again / reopen: "new since last run / closed since last run" memory.
5. Click "📮 Post digest issue", confirm, show the created GitHub issue.
6. End card: "No GitHub token on the Sprite — Sprites connector gateway only."

## Deploy checklist (once Tong is logged in)

- [ ] Fly dashboard: confirm Billing — $1 balance + exact expiry, no card.
- [ ] Org → Connectors → Add connection → GitHub → Tong approves OAuth.
- [ ] Connector detail → Access Configuration → allow Sprite name prefix
      `sir-tinsel` → Save (deny-by-default!).
- [ ] `fly auth login` (Tong) — flyctl v0.5.42 ready at
      ~/workspace/tools/flyctl/bin/fly (official installer, SHA-256 verified).
- [ ] `fly sprites create sir-tinsel --skip-console --idle-timeout 10m`
      (smallest spec; let it sleep when idle to preserve the $1).
- [ ] Copy agent.py in; inside Sprite: `sprite-env connectors find github`
      must say match=connected before anything else.
- [ ] Register http service on 8080 with WATCH_REPO + ALLOW_WRITE=1;
      make the http service public for the demo link.
- [ ] Real triage run + digest issue on Tong's own repo; screenshot/video.
- [ ] Create public GitHub repo under liliu7115-beep, push this folder.
- [ ] Post demo tagging @flydotio; submit code link + demo + description.
- [ ] All before the $1 expires (~2026-12-28); submission itself is open
      until Jan 1 midnight PST, but no new Sprite can be created after expiry.
