#!/usr/bin/env python3
"""
Sir Tinsel, the Repo Butler — a personal GitHub-triage agent for Fly.io Hack-mas.

Runs on a Sprite. Talks to GitHub ONLY through a Sprites connector gateway,
so no GitHub token ever lives on the Sprite:

  * Sprites 2: http://sprite.internal/v1/gateway/github/<connection_id>/<path>
  * Sprites 1: https://api.sprites.dev/v1/gateway/github/<connection_id>/<path>

The gateway base URL is discovered, in order:
  1. $GITHUB_GATEWAY_BASE_URL (explicit override, also used for local tests)
  2. `sprite-env connectors find github` inside the Sprite (gateway_base_url)

No Authorization header is sent — the gateway identifies the calling Sprite
and attaches the stored OAuth credential itself.

The brain is deliberately rule-based: zero model spend, fully deterministic,
and every recommendation shows the rule that produced it.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("PORT", "8080"))
STATE_FILE = Path(os.environ.get("STATE_FILE", "state.json"))
WATCH_REPO = os.environ.get("WATCH_REPO", "").strip()
ALLOW_WRITE = os.environ.get("ALLOW_WRITE", "0") == "1"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

# ---------------------------------------------------------------- connector

_connector_cache: dict = {"at": 0.0, "value": None}


def _find_gateway_in(obj) -> str | None:
    if isinstance(obj, dict):
        for key in ("gateway_base_url", "gateway_url", "gatewayBaseUrl"):
            v = obj.get(key)
            if isinstance(v, str) and v.startswith("http"):
                return v.rstrip("/")
        for v in obj.values():
            found = _find_gateway_in(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_gateway_in(v)
            if found:
                return found
    return None


def discover_connector(force: bool = False) -> dict:
    """Return {match, gateway_base_url, next_step} without any secret."""
    now = time.time()
    if not force and _connector_cache["value"] and now - _connector_cache["at"] < 60:
        return _connector_cache["value"]

    env_url = os.environ.get("GITHUB_GATEWAY_BASE_URL", "").strip().rstrip("/")
    if env_url:
        result = {"match": "connected", "gateway_base_url": env_url,
                  "next_step": "Using GITHUB_GATEWAY_BASE_URL override."}
    else:
        result = {"match": "unknown", "gateway_base_url": None,
                  "next_step": "sprite-env not available (not running on a Sprite?)."}
        for cmd in (["sprite-env", "connectors", "find", "github", "--json"],
                    ["sprite-env", "connectors", "find", "github"]):
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue
            out = (proc.stdout or "").strip()
            if not out:
                continue
            try:
                data = json.loads(out)
            except json.JSONDecodeError:
                m = re.search(r"https?://[^\s\"']+/v1/gateway/github/[A-Za-z0-9_-]+", out)
                if m:
                    result = {"match": "connected", "gateway_base_url": m.group(0),
                              "next_step": "Discovered via sprite-env."}
                    break
                continue
            gateway = _find_gateway_in(data)
            match = data.get("match") if isinstance(data, dict) else None
            connector = data.get("connector", {}) if isinstance(data, dict) else {}
            result = {
                "match": match or ("connected" if gateway else "unknown"),
                "gateway_base_url": gateway,
                "next_step": (data.get("next_step") if isinstance(data, dict) else None)
                             or connector.get("access_reason")
                             or "See the connector detail page in the Fly dashboard.",
            }
            break

    _connector_cache.update(at=now, value=result)
    return result


class GitHubError(RuntimeError):
    pass


def github(method: str, path: str, body: dict | None = None):
    """Call the GitHub REST API through the Sprites connector gateway."""
    conn = discover_connector()
    base = conn.get("gateway_base_url")
    if not base:
        raise GitHubError(
            f"GitHub connector not usable (match={conn.get('match')}). {conn.get('next_step')}")
    url = base + "/" + path.lstrip("/")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "sir-tinsel-repo-butler (Hack-mas)",
        # Deliberately NO Authorization header: the gateway attaches the
        # stored OAuth credential. The token never enters this Sprite.
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise GitHubError(f"GitHub gateway returned HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise GitHubError(f"Cannot reach connector gateway: {e.reason}") from e


# ------------------------------------------------------------------- triage

RULES = [
    ("security", ("security", "vulnerability", "cve", "xss", "injection", "auth bypass"), 50,
     "Security-flavoured: read this before anything else."),
    ("bug", ("bug", "crash", "broken", "regression", "error", "fails", "failure"), 35,
     "Looks like a bug: reproduce first, then fix."),
    ("needs-info", ("question", "help wanted", "how do", "how to", "clarify"), 15,
     "Probably a question: a short answer may close it."),
    ("feature", ("feature", "enhancement", "request", "proposal", "add support"), 10,
     "Feature request: decide yes/no, don't let it rot."),
    ("docs", ("docs", "documentation", "readme", "typo"), 5,
     "Docs: cheap to fix, good first contribution."),
    ("chore", ("chore", "refactor", "cleanup", "dependency", "upgrade", "ci"), 5,
     "Chore: batch it with similar work."),
]


def _age_days(iso: str, now: datetime) -> float:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return 0.0
    return max(0.0, (now - dt).total_seconds() / 86400)


def classify(item: dict, now: datetime) -> dict:
    is_pr = "pull_request" in item or item.get("_kind") == "pr"
    labels = [str(l.get("name", "")).lower() for l in item.get("labels", [])]
    text = (item.get("title", "") + " " + " ".join(labels)).lower()

    category, advice, score = "triage", "Unclassified: read it and label it.", 10
    for name, keywords, points, why in RULES:
        if any(k in text for k in keywords):
            category, advice, score = name, why, points
            break

    reasons = [f"category={category} (+{score})"]
    age = _age_days(item.get("created_at", ""), now)
    idle = _age_days(item.get("updated_at", ""), now)
    if idle >= 30:
        score += 20; reasons.append(f"untouched {idle:.0f}d (+20)")
    elif idle >= 7:
        score += 10; reasons.append(f"untouched {idle:.0f}d (+10)")
    comments = item.get("comments", 0) or 0
    if comments >= 10:
        score += 15; reasons.append(f"{comments} comments (+15)")
    elif comments >= 3:
        score += 5; reasons.append(f"{comments} comments (+5)")
    if is_pr:
        if item.get("draft"):
            score -= 10; reasons.append("draft PR (-10)"); advice = "Draft PR: nudge the author or leave it."
        else:
            score += 15; reasons.append("open PR awaiting review (+15)")
            advice = "PR waiting on a human: review it or say why not."
    if not item.get("assignees"):
        score += 5; reasons.append("nobody assigned (+5)")

    return {
        "number": item.get("number"), "title": item.get("title", ""),
        "url": item.get("html_url", ""), "kind": "pr" if is_pr else "issue",
        "category": category, "score": score, "advice": advice,
        "reasons": reasons, "age_days": round(age, 1), "idle_days": round(idle, 1),
        "comments": comments, "labels": labels,
        "author": (item.get("user") or {}).get("login", "?"),
    }


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_FILE.write_text(json.dumps(state, indent=2))
    except OSError:
        pass  # read-only disk must not kill triage


def triage(repo: str) -> dict:
    if not REPO_RE.match(repo):
        raise GitHubError("Repo must look like owner/name.")
    now = datetime.now(timezone.utc)
    issues = github("GET", f"repos/{repo}/issues?state=open&per_page=50&sort=updated&direction=desc") or []
    pulls = github("GET", f"repos/{repo}/pulls?state=open&per_page=50&sort=updated&direction=desc") or []
    # /issues includes PRs; keep only real issues there, PRs come from /pulls.
    items = [i for i in issues if "pull_request" not in i]
    for p in pulls:
        p = dict(p); p["_kind"] = "pr"; items.append(p)

    ranked = sorted((classify(i, now) for i in items), key=lambda x: -x["score"])

    state = load_state()
    prev = state.get(repo, {})
    prev_numbers = set(prev.get("open_numbers", []))
    current_numbers = {r["number"] for r in ranked}
    diff = {
        "new_since_last": sorted(current_numbers - prev_numbers) if prev else [],
        "closed_since_last": sorted(prev_numbers - current_numbers) if prev else [],
        "first_run": not prev,
    }
    state[repo] = {"open_numbers": sorted(current_numbers),
                   "last_run": now.isoformat(), "runs": prev.get("runs", 0) + 1}
    save_state(state)

    by_cat: dict[str, int] = {}
    for r in ranked:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    return {
        "repo": repo, "generated_at": now.isoformat(),
        "open_total": len(ranked), "by_category": by_cat,
        "top": ranked[:15], "diff": diff,
        "connector": {k: discover_connector().get(k) for k in ("match",)},
    }


def digest_markdown(result: dict) -> str:
    lines = [f"## 🎄 Sir Tinsel's daily repo report — {result['repo']}",
             f"_{result['generated_at']} · {result['open_total']} open items_", ""]
    if result["diff"]["new_since_last"]:
        lines.append(f"🆕 New since last run: {result['diff']['new_since_last']}")
    if result["diff"]["closed_since_last"]:
        lines.append(f"✅ Closed since last run: {result['diff']['closed_since_last']}")
    lines += ["", "| # | Score | Kind | Category | Title | Butler's advice |",
              "|---|-------|------|----------|-------|-----------------|"]
    for r in result["top"]:
        title = r["title"].replace("|", "\\|")[:80]
        lines.append(f"| [#{r['number']}]({r['url']}) | {r['score']} | {r['kind']} | "
                     f"{r['category']} | {title} | {r['advice']} |")
    lines += ["", "_Generated by Sir Tinsel, the Repo Butler — a personal agent on a "
              "Fly.io Sprite, reading GitHub through a Sprites connector (no token on the Sprite)._"]
    return "\n".join(lines)


# -------------------------------------------------------------------- web UI

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>🎄 Sir Tinsel, the Repo Butler 🎅</title>
<style>
 body{margin:0;font-family:"Comic Sans MS","Chalkboard SE",cursive;color:#fff;
  background:repeating-linear-gradient(45deg,#7a0000 0 60px,#00570f 60px 120px,#7a0000 120px 180px)}
 .lights{display:flex;justify-content:space-around;padding:10px 0}
 .lights i{width:18px;height:18px;border-radius:50%;animation:blink .7s infinite alternate}
 @keyframes blink{from{opacity:.25;filter:brightness(.6)}to{opacity:1;filter:brightness(1.8)}}
 h1{text-align:center;font-size:clamp(28px,6vw,54px);margin:6px;
  text-shadow:3px 3px 0 #ff0,-3px -3px 0 #f0f,0 0 24px gold}
 .sub{text-align:center;font-size:18px}
 marquee{background:gold;color:#7a0000;font-weight:bold;padding:6px}
 .card{max-width:920px;margin:18px auto;background:#fffbe6;color:#222;border:8px ridge gold;
  border-radius:18px;padding:20px;box-shadow:0 0 40px #000}
 input{font:inherit;font-size:20px;padding:10px;width:min(420px,80%);border:4px dashed #c00;border-radius:12px}
 button{font:inherit;font-size:20px;padding:10px 22px;border-radius:999px;cursor:pointer;
  background:linear-gradient(#ff5,#f80);border:4px outset #c00;font-weight:bold}
 table{width:100%;border-collapse:collapse;margin-top:14px}
 td,th{border:2px dotted #090;padding:7px;text-align:left;vertical-align:top}
 .score{font-weight:bold;color:#c00;font-size:20px}
 .small{font-size:13px;color:#555} pre{white-space:pre-wrap;background:#111;color:#7f7;padding:12px;border-radius:10px}
</style></head><body>
<div class="lights" id="lights"></div>
<h1>🎄 SIR TINSEL 🎅<br>the Repo Butler</h1>
<p class="sub">Your personal agent, living on a Fly.io Sprite in the world's ugliest sweater.<br>
He reads your GitHub through a <b>Sprites connector</b> — the token never enters the Sprite.</p>
<marquee>★ NOW TRIAGING ★ ISSUES ★ PULL REQUESTS ★ STALE THREADS ★ NO TOKENS ON THE SPRITE ★</marquee>
<div class="card">
 <p id="conn">Checking connector…</p>
 <input id="repo" placeholder="owner/repo" value="__WATCH_REPO__">
 <button onclick="run()">🎁 Triage my repo</button>
 <button onclick="postDigest()" id="digestBtn" style="display:none">📮 Post digest issue</button>
 <div id="out"></div>
</div>
<script>
const colors=['red','gold','lime','cyan','magenta','orange'];
document.getElementById('lights').innerHTML=Array.from({length:24},(_,i)=>
 `<i style="background:${colors[i%6]};animation-delay:${i*0.09}s"></i>`).join('');
let lastRepo='';
fetch('/api/connector').then(r=>r.json()).then(c=>{
 document.getElementById('conn').innerHTML='🔌 GitHub connector: <b>'+c.match+'</b> — '+c.next_step;});
async function run(){
 const repo=document.getElementById('repo').value.trim(); lastRepo=repo;
 const out=document.getElementById('out'); out.innerHTML='<p>🎅 Sir Tinsel is polishing the silverware (fetching GitHub)…</p>';
 const r=await fetch('/api/triage',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({repo})});
 const d=await r.json();
 if(!r.ok){out.innerHTML='<pre>'+JSON.stringify(d,null,2)+'</pre>';return;}
 document.getElementById('digestBtn').style.display='';
 let h=`<h2>${d.repo}: ${d.open_total} open items</h2>`;
 if(d.diff.first_run)h+='<p>🎄 First visit — Sir Tinsel has memorised the current state for next time.</p>';
 if(d.diff.new_since_last.length)h+=`<p>🆕 New since last run: ${d.diff.new_since_last.join(', ')}</p>`;
 if(d.diff.closed_since_last.length)h+=`<p>✅ Closed since last run: ${d.diff.closed_since_last.join(', ')}</p>`;
 h+='<table><tr><th>#</th><th>Score</th><th>Kind</th><th>Category</th><th>Title</th><th>Advice</th></tr>';
 for(const t of d.top)h+=`<tr><td><a href="${t.url}">#${t.number}</a></td><td class="score">${t.score}</td>
  <td>${t.kind}</td><td>${t.category}</td><td>${t.title}<div class="small">${t.reasons.join(' · ')}</div></td>
  <td>${t.advice}</td></tr>`;
 out.innerHTML=h+'</table>';
}
async function postDigest(){
 if(!confirm('Post the digest as a new GitHub issue in '+lastRepo+'?'))return;
 const r=await fetch('/api/digest-issue',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({repo:lastRepo,confirm:true})});
 const d=await r.json();
 alert(r.ok?('Posted: '+d.url):JSON.stringify(d));
}
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self):
        if self.path == "/":
            page = PAGE.replace("__WATCH_REPO__", WATCH_REPO)
            self._send(200, page.encode(), "text/html; charset=utf-8")
        elif self.path == "/api/health":
            self._json(200, {"ok": True, "agent": "sir-tinsel-repo-butler",
                             "watch_repo": WATCH_REPO or None, "allow_write": ALLOW_WRITE})
        elif self.path == "/api/connector":
            conn = discover_connector()
            # Never expose more than status: no gateway URL, no credential.
            self._json(200, {"match": conn.get("match"), "next_step": conn.get("next_step")})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error": "bad JSON"})
        repo = str(payload.get("repo", "")).strip()
        try:
            if self.path == "/api/triage":
                self._json(200, triage(repo))
            elif self.path == "/api/digest-issue":
                if not ALLOW_WRITE:
                    return self._json(403, {"error": "Writes disabled. Set ALLOW_WRITE=1 on the Sprite."})
                if payload.get("confirm") is not True:
                    return self._json(400, {"error": "confirm:true required"})
                result = triage(repo)
                issue = github("POST", f"repos/{repo}/issues", {
                    "title": f"🎄 Sir Tinsel's repo report — {result['generated_at'][:10]}",
                    "body": digest_markdown(result)})
                self._json(201, {"url": issue.get("html_url"), "number": issue.get("number")})
            else:
                self._json(404, {"error": "not found"})
        except GitHubError as e:
            self._json(502, {"error": str(e)})

    def log_message(self, fmt, *args):  # keep Sprite logs readable
        print(f"{self.address_string()} {fmt % args}", flush=True)


def watch_loop():
    """Personal-agent behaviour: re-triage the watched repo every 6 hours."""
    while True:
        time.sleep(6 * 3600)
        if WATCH_REPO:
            try:
                r = triage(WATCH_REPO)
                print(f"[watch] {WATCH_REPO}: {r['open_total']} open, "
                      f"new={r['diff']['new_since_last']}", flush=True)
            except Exception as e:  # noqa: BLE001 - a butler never crashes the house
                print(f"[watch] failed: {e}", flush=True)


if __name__ == "__main__":
    threading.Thread(target=watch_loop, daemon=True).start()
    print(f"Sir Tinsel serving on :{PORT} (watch={WATCH_REPO or '-'}, write={ALLOW_WRITE})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
