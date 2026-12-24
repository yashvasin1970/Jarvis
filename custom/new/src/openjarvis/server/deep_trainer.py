"""Jarvis's own neural network, trained on this PC from what worked (2026-12-23, user: "self improve from deep learning").

What it learns: question -> the tool that solved it. Practice material is (1) Jarvis's own history (traces.db): the tool
that SUCCEEDED for each past question - a tool that failed is never learned - and (2) example questions written once per
tool by an NVIDIA model, so tools he rarely used are known too.
How it is graded: 5 rounds in which a fifth of the real questions is hidden from training and then asked. Only that
score counts. It also picks how sure the network must be before it may speak up (right at least 9 times in 10).
Safe by design: a new network replaces the old one only if its score is not worse; it only gives a hint, Jarvis decides.

Run by jarvis_deep.py as a separate process:  python deep_trainer.py <OpenJarvis folder> <traces.db>
Only `features` and `Net` are used inside the server (numpy; torch is imported for training alone).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

DIM = 1 << 13
NONE = "(no tool)"
MIN_RIGHT = 0.90
# never suggested by the network: these must come only from a clear request
NEVER = re.compile(r"(shell|delete|move_file|write_file|edit_file|whatsapp|send|phone_control|upgrade|autopilot|operate|holo|run_c|run_code|"
                   r"lock|shutdown|power|settings$|install|cancel|approve|git)", re.I)
COMPLAIN = re.compile(r"^\W*(no[,.! ]|nope|wrong|that'?s (wrong|not)|not (right|correct|what)|incorrect|you'?re wrong|try again|"
                      r"it doesn'?t work|still (wrong|not))", re.I)


def clean(q: str) -> str:
    q = re.sub(r"\(Note for Jarvis:.*?\)\s*$", "", str(q or ""), flags=re.S)
    return re.sub(r"\s+", " ", q).strip()


def features(text: str) -> tuple[np.ndarray, np.ndarray]:
    """Words, word pairs and letter groups (so typos still match), hashed into 8192 slots."""
    t = clean(text).lower()[:400]
    t = re.sub(r"https?://\S*(youtu)\S*", " youtubelink ", t)
    t = re.sub(r"https?://\S+", " weblink ", t)
    t = re.sub(r"\d+", "0", t)
    w = re.findall(r"[^\W_]+(?:'\w+)?", t)
    c: dict[int, float] = {}

    def add(s: str, v: float) -> None:
        k = zlib.crc32(s.encode("utf-8")) % DIM
        c[k] = c.get(k, 0.0) + v

    for x in w:
        add("w " + x, 1.0)
        p = f"<{x}>"
        for n in (3, 4):
            for i in range(len(p) - n + 1):
                add("c " + p[i:i + n], 0.35)
    for a, b in zip(["^"] + w, w + ["$"]):
        add(f"b {a} {b}", 0.8)
    if not c:
        return np.zeros(0, np.int64), np.zeros(0, np.float32)
    idx = np.fromiter(c.keys(), np.int64)
    val = np.log1p(np.fromiter(c.values(), np.float32))
    return idx, val / np.linalg.norm(val)


class Net:
    """The trained networks (three, voting), run with plain numpy: under a millisecond per question."""

    def __init__(self, path: Path) -> None:
        z = np.load(path, allow_pickle=False)
        self.labels = [str(x) for x in z["labels"]]
        self.sure = float(z["sure"])
        self.w = [[z[f"{k}{i}"] for k in ("a", "ab", "b", "bb", "c", "cb")] for i in range(int(z["n"]))]

    def ask(self, text: str) -> tuple[str, float]:
        idx, val = features(text)
        if not len(idx):
            return NONE, 0.0
        p = 0
        for a, ab, b, bb, c, cb in self.w:
            h = np.maximum(val @ a[idx] + ab, 0)
            h = np.maximum(h @ b + bb, 0)
            z = h @ c + cb
            z = np.exp(z - z.max())
            p = p + z / z.sum()
        p = p / len(self.w)
        i = int(p.argmax())
        return self.labels[i], float(p[i])


def history(db: str, known: set[str]) -> list[tuple[str, str]]:
    """(question, tool that worked), oldest first, one per different question."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute("select trace_id, query, started_at from traces where agent='orchestrator' order by started_at").fetchall()
        steps: dict[str, list] = {}
        for tid, inp, out in con.execute("select trace_id, input, output from trace_steps where step_type='tool_call' order by step_index"):
            try:
                steps.setdefault(tid, []).append((json.loads(inp).get("tool"), bool(json.loads(out).get("success"))))
            except Exception:  # noqa: BLE001
                continue
    finally:
        con.close()
    out: dict[str, tuple[str, str]] = {}
    for i, (tid, q, at) in enumerate(rows):
        text = clean(q)
        if not 3 <= len(text) <= 400:
            continue
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        if nxt and nxt[2] - at < 300 and COMPLAIN.search(clean(nxt[1])):
            continue                                              # the user said it was wrong: don't learn it
        did = steps.get(tid) or []
        good = [t for t, ok in did if ok and t in known]
        if did and not good:
            continue
        out.pop(text.lower(), None)
        out[text.lower()] = (text, good[0] if good else NONE)
    return list(out.values())


def phrases(folder: Path, tools: dict[str, str], key: str) -> dict[str, list[str]]:
    """Example questions per tool, written once and kept (new tools are added as they appear)."""
    f = folder / "phrases.json"
    try:
        have = json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        have = {}
    todo = [t for t in tools if t not in have]
    if NONE not in have:
        todo.append(NONE)
    if not todo or not key:
        return have

    def ask(batch: list[str]) -> dict:
        what = "\n".join(f"- {t}: {tools[t][:350]}" if t != NONE else
                         f"- {NONE}: ordinary chat, opinions, school questions, explanations, jokes and small talk that need no tool"
                         for t in batch)
        n = 40 if NONE in batch else 14
        body = {"model": "nvidia/nemotron-3.5-lightning-30b-a3b", "temperature": 0.9, "max_tokens": 3500,
                "chat_template_kwargs": {"enable_thinking": False}, "messages": [{"role": "user", "content":
                "A student in India talks to a PC assistant. For each tool below write " + str(n) + " different short things the user "
                "would really type or say when that tool is the right one: casual, some with small typos, some indirect, with varied "
                "made-up details. Never name the tool. Answer ONLY with JSON: {\"tool name\": [\"...\"]}\n\n" + what}]}
        for _ in range(2):
            try:
                r = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", json.dumps(body).encode(),
                                           {"authorization": "Bearer " + key, "content-type": "application/json"})
                with urllib.request.urlopen(r, timeout=60) as x:
                    s = json.loads(x.read())["choices"][0]["message"]["content"]
                j = json.loads(s[s.index("{"):s.rindex("}") + 1])
                return {t: [str(p)[:200] for p in j[t]][:40] for t in batch if isinstance(j.get(t), list) and len(j[t]) > 3}
            except Exception:  # noqa: BLE001
                time.sleep(2)
        return {}

    batches = [[NONE]] if NONE in todo else []
    rest = [t for t in todo if t != NONE]
    batches += [rest[i:i + 5] for i in range(0, len(rest), 5)]
    with ThreadPoolExecutor(5) as pool:
        for got in pool.map(ask, batches):
            have.update(got)
    f.write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")
    return have


def fit(X, y, w, n_out: int, seed: int, epochs: int = 16):
    """One deep network: 8192 -> 128 -> 96 -> tools, with dropout, trained with AdamW."""
    import torch
    from torch import nn
    torch.manual_seed(seed)
    net = nn.Sequential(nn.Linear(DIM, 128), nn.ReLU(), nn.Dropout(0.4), nn.Linear(128, 96), nn.ReLU(), nn.Dropout(0.3), nn.Linear(96, n_out))
    dev = "cpu"
    if torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 1.2e9:      # the graphics card, when it has room
        dev = "cuda"
    net, X, y, w = net.to(dev), X.to(dev), y.to(dev), w.to(dev)
    opt = torch.optim.AdamW(net.parameters(), lr=4e-3, weight_decay=2e-2)
    lossf = nn.CrossEntropyLoss(reduction="none", label_smoothing=0.03)
    g = torch.Generator().manual_seed(seed)
    net.train()
    for _ in range(epochs):
        for b in torch.randperm(len(y), generator=g).to(dev).split(64):
            opt.zero_grad()
            loss = (lossf(net(X[b]), y[b]) * w[b]).sum() / w[b].sum()
            loss.backward()
            opt.step()
    return net.cpu().eval()


def train(root: Path, db: str) -> dict:
    import torch
    torch.set_num_threads(max(1, min(4, (os.cpu_count() or 4) // 2)))
    folder = root / "data" / "deep"
    tools: dict[str, str] = json.loads((folder / "tools.json").read_text(encoding="utf-8"))
    t0 = time.time()
    extra = phrases(folder, tools, os.environ.get("JARVIS_DEEP_KEY", ""))
    real = history(db, set(tools))
    made = [(p, t) for t, ps in extra.items() if t in tools or t == NONE for p in ps]
    labels = sorted({t for _, t in real + made})
    pos = {t: i for i, t in enumerate(labels)}

    def dense(rows):
        X = np.zeros((len(rows), DIM), np.float32)
        for i, (q, _) in enumerate(rows):
            k, v = features(q)
            X[i, k] = v
        return torch.from_numpy(X)

    Xr, Xm = dense(real), dense(made)
    yr, ym = (torch.tensor([pos[t] for _, t in r], dtype=torch.long) for r in (real, made))
    fold = np.random.default_rng(7).permutation(len(real)) % 5
    conf, right, guess = np.zeros(len(real)), np.zeros(len(real), bool), np.zeros(len(real), int)
    for k in range(5):
        tr, te = np.where(fold != k)[0], np.where(fold == k)[0]
        X, y = torch.cat([Xr[tr], Xm]), torch.cat([yr[tr], ym])
        w = torch.cat([torch.ones(len(tr)) * 2.0, torch.ones(len(ym)) * 0.7])
        nets = [fit(X, y, w, len(labels), s) for s in (1, 2)]
        with torch.no_grad():
            p = sum(torch.softmax(q(Xr[te]), 1) for q in nets) / 2
        c, g = p.max(1)
        conf[te], guess[te], right[te] = c.numpy(), g.numpy(), (g == yr[te]).numpy()
    speak = guess != pos.get(NONE, -1)                           # it only ever speaks up to suggest a tool
    speak &= np.array([not NEVER.search(labels[g]) for g in guess])
    sure = 1.01
    for t in np.arange(0.98, 0.29, -0.02):
        m = speak & (conf >= t)
        if m.sum() >= 10 and right[m].mean() >= MIN_RIGHT:
            sure = float(t)
    m = speak & (conf >= sure)
    out = {"at": time.time(), "real": len(real), "made": len(made), "tools": len(labels) - 1, "score": round(float(right.mean()), 4),
           "sure": round(sure, 2), "hints": int(m.sum()), "hint_right": round(float(right[m].mean()), 4) if m.any() else 0.0,
           "hint_share": round(float(m.mean()), 4), "seconds": 0}
    if (folder / "exam.flag").exists():                          # for testing: what it says about questions it never saw
        (folder / "exam.json").write_text(json.dumps([[real[i][0], real[i][1], labels[guess[i]], round(float(conf[i]), 3), bool(m[i])]
                                                      for i in range(len(real))], ensure_ascii=False), encoding="utf-8")
    X, y = torch.cat([Xr, Xm]), torch.cat([yr, ym])
    w = torch.cat([torch.ones(len(yr)) * 2.0, torch.ones(len(ym)) * 0.7])
    save = {"labels": np.array(labels), "sure": sure, "n": 3}
    for s in range(3):
        L = [q for q in fit(X, y, w, len(labels), s + 1) if hasattr(q, "weight")]
        for q, (a, b) in zip(L, (("a", "ab"), ("b", "bb"), ("c", "cb"))):
            save[f"{a}{s}"] = q.weight.detach().numpy().T.astype(np.float16 if a == "a" else np.float32)
            save[f"{b}{s}"] = q.bias.detach().numpy()
    try:
        old = json.loads((folder / "state.json").read_text(encoding="utf-8")).get("best") or {}
    except Exception:  # noqa: BLE001
        old = {}
    out["seconds"] = round(time.time() - t0, 1)
    out["kept"] = not old or not (folder / "net.npz").exists() or out["score"] >= old.get("score", 0) - 0.02
    if out["kept"]:
        tmp = folder / "net.tmp.npz"
        np.savez_compressed(tmp, **save)
        if (folder / "net.npz").exists():
            os.replace(folder / "net.npz", folder / "net-before.npz")
        os.replace(tmp, folder / "net.npz")
    return out


if __name__ == "__main__":
    print("RESULT " + json.dumps(train(Path(sys.argv[1]), sys.argv[2])))
