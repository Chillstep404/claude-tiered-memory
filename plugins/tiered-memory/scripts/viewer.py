"""Memory viewer: a small local web page to see, search, edit and delete memories.

  python viewer.py               start and open it in your browser
  python viewer.py --background  start it detached (used by /tiered-memory:viewer)

Only listens on 127.0.0.1 and every request needs a random token from the URL,
so other websites can't touch your memory. Stops by itself after 2 idle hours.
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from store import data_dir, log, memory, memory_path  # noqa: E402
from tiered_memory import GREY, KINDS, LONG, MEDIUM, TIERS, Blocked, norm_scope  # noqa: E402

TOKEN = secrets.token_urlsafe(16)
IDLE_LIMIT = 2 * 3600
last_hit = time.time()


def _row(m) -> dict:
    return {"id": m.id, "text": m.text, "tier": m.tier, "kind": m.kind, "scope": m.scope,
            "confidence": round(m.confidence, 2), "importance": round(m.importance, 2),
            "strength": round(m.strength, 2), "days": len(m.mentions), "uses": m.uses,
            "source": m.source, "conflicts_with": m.conflicts_with, "locked": m.locked, "review": m.review,
            "created": time.strftime("%Y-%m-%d", time.localtime(m.created)),
            "last_seen": time.strftime("%Y-%m-%d %H:%M", time.localtime(m.last_seen))}


def api(path: str, body: dict) -> dict:
    with memory(write=path != "/api/list") as mem:
        if path == "/api/list":
            q = (body.get("q") or "").strip()
            items = mem.recall(q, k=200, reinforce=False) if q else \
                sorted(mem.items, key=lambda m: (TIERS.index(m.tier), -m.importance, -m.last_seen))
            return {"items": [_row(m) for m in items], "stats": mem.stats(),
                    "meaning": bool(mem.encode), "file": str(memory_path())}
        m = mem.get(body.get("id")) if body.get("id") else None
        if path == "/api/add":
            try:
                m = mem.remember(body["text"], subject="user", source="user", confidence=0.95,
                                 kind=body.get("kind") or None)
            except Blocked as b:
                return {"ok": False, "error": f"On your never-save list ({b.rule})"}
            mem.consolidate(save=False)
            return {"ok": True, "item": _row(m)}
        if not m:
            return {"ok": False, "error": "not found"}
        if path == "/api/save":
            if body.get("text") and body["text"] != m.text:
                m.text = " ".join(body["text"].split())
            if body.get("tier") in (LONG, MEDIUM, GREY):
                m.tier = body["tier"]
                if m.tier != GREY:
                    m.confidence = max(m.confidence, 0.8)
                    m.conflicts_with = None
            if body.get("kind") in KINDS:
                m.kind = body["kind"]
            if body.get("scope"):
                m.scope = norm_scope(body["scope"])
            m.source = "user"
            m.review = None
        elif path == "/api/lock":
            mem.lock(m.id, not m.locked)
        elif path == "/api/confirm":
            mem.confirm(m.id, by_user=True)
        elif path == "/api/delete":
            mem.deny(m.id, force=True)
            return {"ok": True}
        return {"ok": True, "item": _row(mem.get(m.id) or m)}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _ok_token(self) -> bool:
        q = parse_qs(urlparse(self.path).query)
        return secrets.compare_digest(self.headers.get("X-Token") or (q.get("t") or [""])[0], TOKEN)

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        global last_hit
        last_hit = time.time()
        if urlparse(self.path).path == "/" and self._ok_token():
            return self._send(200, PAGE.replace("__TOKEN__", TOKEN).encode(), "text/html; charset=utf-8")
        self._send(403, b"Open the link printed by viewer.py", "text/plain")

    def do_POST(self):
        global last_hit
        last_hit = time.time()
        if not self._ok_token() or self.headers.get("Content-Type") != "application/json":
            return self._send(403, b"{}", "application/json")
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            out = api(urlparse(self.path).path, body)
            self._send(200, json.dumps(out, ensure_ascii=False).encode(), "application/json")
        except Exception as e:
            self._send(500, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")


def free_port(preferred: int = 8765) -> int:
    for port in [preferred] + list(range(8766, 8800)):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return 0


def main():
    port = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{srv.server_port}/?t={TOKEN}"
    (data_dir() / "viewer.url").write_text(url, encoding="utf-8")
    print(f"Memory viewer: {url}\n(close this window to stop it)", flush=True)
    log("viewer_start", port=srv.server_port)

    def idle_watch():
        while time.time() - last_hit < IDLE_LIMIT:
            time.sleep(60)
        srv.shutdown()
    threading.Thread(target=idle_watch, daemon=True).start()
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    srv.serve_forever()


def background():
    """Start a detached copy and print its URL."""
    url_file = data_dir() / "viewer.url"
    url_file.unlink(missing_ok=True)
    kw = {"creationflags": 0x00000008 | 0x00000200 | 0x08000000} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen([sys.executable, str(HERE / "viewer.py")], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
    for _ in range(50):
        if url_file.exists():
            print("Memory viewer opened in your browser:", url_file.read_text(encoding="utf-8"))
            return
        time.sleep(0.1)
    print("Viewer is starting; if no browser tab opened, run: python", HERE / "viewer.py")


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Memory</title>
<style>
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e4e3df;--accent:#3d5afe;
--long:#2e7d32;--medium:#1565c0;--grey:#8d6e63;--short:#9e9e9e}
@media(prefers-color-scheme:dark){:root{--bg:#161615;--card:#1f1f1d;--ink:#ecece8;--mute:#9a9a94;--line:#33332f}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--ink)}
header{position:sticky;top:0;background:var(--bg);padding:16px 24px 8px;border-bottom:1px solid var(--line);z-index:2}
h1{font-size:20px;margin:0 0 10px}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
input,select,textarea,button{font:inherit;color:inherit;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px 10px}
input[type=search]{flex:1;min-width:220px}button{cursor:pointer}button.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
.tabs button{border-radius:999px}.tabs button.on{background:var(--ink);color:var(--bg)}
main{padding:16px 24px;max-width:1000px}.stats{color:var(--mute);font-size:13px;margin-top:6px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:8px 0}
.top{display:flex;gap:8px;align-items:flex-start}.text{flex:1;outline:none;border-radius:6px;padding:2px 4px}
.text:focus{background:var(--bg)}.pill{font-size:12px;padding:1px 8px;border-radius:999px;color:#fff;white-space:nowrap}
.meta{color:var(--mute);font-size:12.5px;margin-top:6px;display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.meta select{font-size:12.5px;padding:2px 6px}.actions button{font-size:12.5px;padding:3px 9px}
.bar{display:inline-block;width:46px;height:6px;background:var(--line);border-radius:3px;vertical-align:middle}
.bar i{display:block;height:100%;background:var(--accent);border-radius:3px}.warn{color:#c62828}
.empty{color:var(--mute);padding:40px 0;text-align:center}
</style></head><body>
<header><h1>Memory</h1>
<div class="row"><input type="search" id="q" placeholder="Search by meaning or words…">
<span class="tabs row" id="tabs"></span></div>
<div class="row" style="margin-top:8px"><input id="newText" placeholder="Add a memory, e.g. User prefers Python" style="flex:1">
<select id="newKind"><option value="">kind: auto</option></select><button class="primary" id="addBtn">Add</button></div>
<div class="stats" id="stats"></div></header>
<main id="list"></main>
<script>
const T="__TOKEN__",KINDS=["instruction","identity","preference","project","decision","location","progress","fact"],TIERS=["all","long","medium","grey","short"];
let tab="all",items=[],timer;
const $=s=>document.querySelector(s);
async function call(p,b={}){const r=await fetch(p,{method:"POST",headers:{"Content-Type":"application/json","X-Token":T},body:JSON.stringify(b)});return r.json()}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
KINDS.forEach(k=>$("#newKind").insertAdjacentHTML("beforeend",`<option>${k}</option>`));
function tabs(stats){$("#tabs").innerHTML=TIERS.map(t=>`<button class="${t==tab?"on":""}" data-t="${t}">${t}${t=="all"?"":" "+(stats[t]||0)}</button>`).join("")}
async function load(){const d=await call("/api/list",{q:$("#q").value});items=d.items;tabs(d.stats);
$("#stats").textContent=`${items.length} shown · search by meaning: ${d.meaning?"on":"off"} · ${d.file}`;render()}
function render(){const list=items.filter(m=>tab=="all"||m.tier==tab);
if(!list.length){$("#list").innerHTML='<div class="empty">Nothing here yet.</div>';return}
$("#list").innerHTML=list.map(m=>`<div class="card" data-id="${m.id}"><div class="top">
<span class="pill" style="background:var(--${m.tier})">${m.tier}</span>
<div class="text" contenteditable="${m.tier!="short"}">${esc(m.text)}</div></div>
<div class="meta">${m.tier=="short"?"":`<select data-f="tier">${["long","medium","grey"].map(t=>`<option ${t==m.tier?"selected":""}>${t}</option>`).join("")}</select>
<select data-f="kind">${KINDS.map(k=>`<option ${k==m.kind?"selected":""}>${k}</option>`).join("")}</select>`}
<span title="confidence">sure <span class="bar"><i style="width:${m.confidence*100}%"></i></span></span>
<span title="strength: fades unless it comes up">fresh <span class="bar"><i style="width:${m.strength*100}%"></i></span></span>
<span>said on ${m.days} day${m.days==1?"":"s"}</span>${m.scope!="global"?`<span>project: ${esc(m.scope)}</span>`:""}
<span>from ${esc(m.source)}</span><span>last ${m.last_seen}</span>
${m.conflicts_with?`<span class="warn">conflicts with another memory</span>`:""}
<span class="actions">${m.tier=="grey"?`<button data-a="confirm">✓ Confirm</button>`:""}
<button data-a="lock">${m.locked?"🔓 Unlock":"🔒 Lock"}</button>
<button data-a="save" hidden>Save</button><button data-a="delete">Delete</button></span></div></div>`).join("")}
$("#tabs").onclick=e=>{if(e.target.dataset.t){tab=e.target.dataset.t;tabs(Object.fromEntries(TIERS.map(t=>[t,items.filter(m=>m.tier==t).length])));render()}};
$("#q").oninput=()=>{clearTimeout(timer);timer=setTimeout(load,250)};
$("#addBtn").onclick=async()=>{const t=$("#newText").value.trim();if(!t)return;const r=await call("/api/add",{text:t,kind:$("#newKind").value});if(r&&r.ok===false){alert(r.error);return}$("#newText").value="";load()};
$("#newText").onkeydown=e=>{if(e.key=="Enter")$("#addBtn").click()};
$("#list").addEventListener("input",e=>{const c=e.target.closest(".card");c.querySelector('[data-a="save"]').hidden=false});
$("#list").addEventListener("change",async e=>{const c=e.target.closest(".card");if(!e.target.dataset.f)return;
await call("/api/save",{id:c.dataset.id,[e.target.dataset.f]:e.target.value});load()});
$("#list").addEventListener("click",async e=>{const a=e.target.dataset.a;if(!a)return;const c=e.target.closest(".card"),id=c.dataset.id;
if(a=="delete"&&!confirm("Delete this memory?"))return;
if(a=="save")await call("/api/save",{id,text:c.querySelector(".text").innerText});else await call("/api/"+a,{id});load()});
load();
</script></body></html>"""

if __name__ == "__main__":
    if "--background" in sys.argv:
        background()
    else:
        main()
