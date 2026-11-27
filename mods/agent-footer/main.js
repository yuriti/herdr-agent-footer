// Agent footer: a 32 px strip under each Claude Code / Codex terminal.
// Left: session tokens, context fill and a compact bar (details on hover/click).
// Right: our own dictation for Claude Code and Codex (Apple or an asr_server.py engine), typed into the prompt.
// Statistics go through Agent Manager's core;
// other terminals keep the regular pane header (pane.js).
import { div, svg, PathBuilder } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { appHome, checking, exec, focused, hc, nextCommand, notify, panes, props, readTextFile, run, settings, terminals, theme, window, writeTextFile } from "herdr";
import Pane from "./pane.js";
import CodexDictation, { codexSession } from "./codex-dictation.js";

const MIC = "mods/agent-footer/mic.svg";
const LOCAL = /^t[0-9a-z]+$/;
const PYTHONS = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "python3"];
let python = null;

async function runPython(script, args, timeout, fallback) {
  if (!python) {
    for (const p of PYTHONS) {
      try {
        const r = await exec(p, ["-c", "import tomllib"], { timeout: 4000 });
        if (r.code === 0) { python = p; break; }
      } catch {}
    }
    if (!python) throw new Error("Python 3.11+ is required");
  }
  const r = await exec(python, ["-I", `${appHome()}/mods/${script}`, ...args], { timeout });
  let data = null;
  try { data = JSON.parse(r.stdout); } catch {}
  if (!data) throw new Error(r.stderr.trim().split("\n").pop() || fallback);
  if (r.code !== 0 && data.error) throw new Error(data.error);
  return data;
}

function amctl(args, timeout = 8000) {
  return runPython("agent-manager/core/amctl.py", args, timeout, "Agent Manager core did not respond");
}

function runDictation(operation, ...args) {
  return runPython("agent-footer/codex-dictation.py", [operation, ...args],
    operation === "dictation-record" ? 600000 : 5000, "Dictation helper did not respond");
}

function agentOf(terminal) {
  const app = terminal?.report?.app ?? terminal?.status?.app;
  const key = terminal?.program?.key;
  if (key === "claude" || app === "claude-code") return "claude";
  if (key === "codex" || app === "codex") return "codex";
  return null;
}

const fmt = (n) => (n == null ? "—" : n >= 1e6 ? `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)}M` : n >= 1e4 ? `${Math.round(n / 1e3)}k` : String(n));
// "claude-opus-5-5[1m]" -> "Opus 5.5", "gpt-6.2-sol" -> "GPT-6.2 Sol"; unknown names stay as they are.
function prettyModel(id) {
  if (!id) return null;
  const m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?/.exec(id);
  if (m) return `${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}${m[3] ? "." + m[3] : ""}${/\[1m\]/i.test(id) ? " 1M" : ""}`;
  const g = /^gpt-([\d.]+)(.*)$/i.exec(id);
  if (g) return `GPT-${g[1]}${g[2].split("-").filter(Boolean).map((w) => " " + w[0].toUpperCase() + w.slice(1)).join("")}`;
  return id;
}
const full = (n) => (n == null ? "—" : String(n).replace(/\B(?=(\d{3})+(?!\d))/g, " "));

// Agents started from a visible agent (hc run --bg ...) open as splits beside it:
// an orchestrator's first helper to the right, the next ones (and helpers' helpers) below.
const placedChildren = new Set();
const GRID_COLS = 3;                  // helper grid to the right of the person's session: columns
const GRID_ROWS = 3;                  // ... and rows per column (9 helper panes at most; the rest wait in the sidebar tree)
const PARENT_SHARE = [0.62, 0.5, 0.4];  // the session's share of the width with 1, 2, 3 helper columns
const CELL_PX = 8.5;                  // approximate terminal column width, logical px (sizes come in cells only)
const ROW_PX = 17;                    // approximate terminal row height, logical px

// A pane made by terminal.keep takes focus when it appears (later, after the core replies).
// The person didn't ask for it, so focus goes back to where they were just before, in any tab.
// Shared by every footer copy in this window; checked every 50 ms so typing isn't caught.
const focusGuards = new Map();   // child terminal -> give up at (ms)
let lastFocus = null;            // the person's own focus: { tab, pane }
function guardFocus() {
  const f = focused();
  if (!f?.pane) return;
  const shown = panes();
  const now = Date.now();
  let stolen = null;
  for (const [term, until] of focusGuards) {
    const p = shown.find((x) => x.terminal === term);
    if (p) {
      focusGuards.delete(term);
      if (f.pane === p.pane) stolen = p;
    } else if (now > until) focusGuards.delete(term);
  }
  if (stolen && lastFocus && lastFocus.pane !== stolen.pane && shown.some((x) => x.pane === lastFocus.pane)) {
    if (f.tab !== lastFocus.tab) run("tab.select", { id: lastFocus.tab });
    run("pane.focus", { pane: lastFocus.pane });
    return;
  }
  lastFocus = { tab: f.tab, pane: f.pane };
}

const LIMIT_NAME = { "5h": "5-hour limit", week: "Weekly limit", spend: "Spend limit" };
function untilReset(at) {
  if (!at) return "";
  const m = Math.max(0, Math.round((at * 1000 - Date.now()) / 60000));
  if (m < 60) return `in ${m} min`;
  if (m < 1440) return `in ${Math.floor(m / 60)} h ${m % 60} min`;
  const d = new Date(at * 1000);
  return `${d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })} ${d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`;
}

// A limit as a short label ("5h", "wk") and a small ring: grey track, coloured arc clockwise
// from 12 o'clock; the numbers are in the tooltip. Drawn natively (Window.paint_path).
// Narrow footer: parts go one by one (width in px at zoom 1), in this order: weekly limit,
// token count, context %, 5-hour limit, and the model last. The title and the mic stay.
// Everything hidden is still in the usage tooltip.
const HIDE_BELOW = { week: 720, tokens: 620, context: 520, "5h": 440, model: 340 };

const LIMIT_SHORT = { "5h": "5h", week: "wk", spend: "$" };
const RING = 12;      // px
const R = 36;         // radius, % of the box
const pt = (deg) => {
  const a = (deg - 90) * Math.PI / 180;
  return [`${(50 + R * Math.cos(a)).toFixed(2)}%`, `${(50 + R * Math.sin(a)).toFixed(2)}%`];
};
function arc(used) {
  const b = PathBuilder.stroke(2);
  if (used >= 99.5) {   // a whole circle: two halves
    return b.move_to(...pt(0)).arc_to(`${R}%`, `${R}%`, 0, false, true, ...pt(180)).arc_to(`${R}%`, `${R}%`, 0, false, true, ...pt(360)).build();
  }
  return b.move_to(...pt(0)).arc_to(`${R}%`, `${R}%`, 0, used > 50, true, ...pt(used * 3.6)).build();
}
function limitDot(t, w, lim) {
  const used = Math.max(0, Math.min(100, w.used ?? 0));
  const c = used >= 90 ? t.blocked : used >= 70 ? t.working : t.accent;
  const paint = globalThis.window.paint_path;   // the herdr import shadows the GPUI window
  return h_flex().id(`agent-footer-limit-${w.key}`).flex_none().gap(3).items_center()
    .tooltip(`${LIMIT_NAME[w.key] ?? w.key}: ${Math.round(used)}% used\nResets ${untilReset(w.resets_at)}${lim?.credits != null ? `\nCredits: ${lim.credits}` : ""}${lim?.plan ? `\nPlan: ${lim.plan}` : ""}`)
    .child(div().text_size(10).text_color(t.dim).child(LIMIT_SHORT[w.key] ?? w.key))
    .child(div().flex_none().relative().size(RING)
      .child(paint.call(globalThis.window, arc(100), t.input).absolute().top(0).left(0).size_full())
      .when(used >= 1, (el) => el.child(paint.call(globalThis.window, arc(Math.max(4, used)), c).absolute().top(0).left(0).size_full())));
}

// Space as push-to-talk, only while a Codex / Claude Code terminal has focus. A key binding
// swallows the key, so "space" is added to keys.json (terminal section) when an agent terminal
// is focused and removed otherwise; the mod types the space itself until a hold is detected.
// Escape works the same way, but only while dictation records: it stops dictation instead of
// reaching the agent (where it would interrupt the turn).
const BIND = { space: "agent-footer.space", escape: "agent-footer.escape", enter: "agent-footer.enter" };
const bound = {};      // key -> what keys.json says, as far as this window knows
const wanted = {};
let keysSyncing = false;
async function bindKey(key, want) {
  wanted[key] = want;
  if (keysSyncing || bound[key] === want) return;
  keysSyncing = true;
  try {
    const path = `${appHome()}/keys.json`;
    const text = await readTextFile(path);
    const data = text ? JSON.parse(text) : {};
    const term = data.terminal ?? (data.terminal = {});
    let changed = false;
    for (const [k, action] of Object.entries(BIND)) {
      if (wanted[k] == null) continue;
      const has = term[k] === action;
      if (wanted[k] && !has && term[k] == null) { term[k] = action; changed = true; }
      else if (!wanted[k] && has) { delete term[k]; changed = true; }
    }
    if (changed) await writeTextFile(path, JSON.stringify(data, null, 2) + "\n", text);
    for (const [k, action] of Object.entries(BIND)) if (wanted[k] != null) bound[k] = term[k] === action ? true : (term[k] == null ? false : wanted[k]);
  } catch (e) {
    console.log("agent-footer: keys.json", String(e?.message ?? e));
  } finally {
    keysSyncing = false;
  }
  if (Object.keys(wanted).some((k) => wanted[k] !== bound[k])) bindKey(key, wanted[key]);   // changed meanwhile
}
const bindSpace = (want) => bindKey("space", want);

// Recogniser (docs/asr-contract.md): "apple" (built into macOS) or a server engine that
// asr_server.py keeps in memory while Herdr runs (local models) or calls (cloud engines).
const ENGINES = {
  apple: "Apple",
  gigaam: "GigaAM",
  whisper: "Whisper",
  parakeet: "Parakeet",
  openai: "OpenAI",
  deepgram: "Deepgram",
};
const engineFile = () => `${appHome()}/data/agent-footer/engine`;
const asrData = () => `${appHome()}/data/agent-footer/asr`;
let engine = null;              // null until read
let engineLoading = null;
let engineList = null;          // asr_engines.py list, null until read
let installing = null;          // { id, promise } while an engine installs
const chosen = new Set();       // palette commands being handled (all footer copies hear them)
function loadEngine() {
  engineLoading ??= readTextFile(engineFile()).then((t) => {
    const id = (t ?? "").trim();
    engine = id in ENGINES ? id : "apple";
    if (engine !== "apple") asrServer(engine, "--daemon");   // preload with Herdr
  }).catch(() => { engine = "apple"; });
  return engineLoading;
}
async function engineVenvPython(id) {
  const legacy = id === "gigaam" ? [`${appHome()}/data/agent-footer/gigaam/venv/bin/python`] : [];
  for (const p of [`${asrData()}/${id}/venv/bin/python`, ...legacy]) {
    try { if ((await exec(p, ["-c", "pass"], { timeout: 4000 })).code === 0) return p; } catch {}
  }
  return null;
}
async function asrServer(id, flag) {
  const p = await engineVenvPython(id);
  if (!p) return;
  return exec(p, ["-I", `${appHome()}/mods/agent-footer/asr_server.py`, "--engine", id, flag], { timeout: 70000 }).catch(() => {});
}
async function loadEngineList(force = false) {
  if (engineList && !force) return engineList;
  try {
    const list = await runPython("agent-footer/asr_engines.py", ["list"], 15000, "Engine list unavailable");
    engineList = [{ id: "apple", name: "Apple", installed: true, supported: true }, ...list];
  } catch (e) {
    console.log("agent-footer: engines", String(e?.message ?? e));
    engineList ??= [{ id: "apple", name: "Apple", installed: true, supported: true }];
  }
  return engineList;
}
const engineInfo = (id) => (engineList ?? []).find((e) => e.id === id);
// Every footer copy hears a palette command; the first one switches, the rest see it done.
async function setEngine(next) {
  await loadEngine();
  if (engine === next) return false;
  const prev = engine;
  engine = next;
  try {
    const before = await readTextFile(engineFile()).catch(() => null);
    await writeTextFile(engineFile(), next + "\n", before);
  } catch (e) { console.log("agent-footer: engine", String(e?.message ?? e)); }
  if (next !== "apple") asrServer(next, "--daemon");   // replaces a server of another engine
  else if (prev !== "apple") asrServer(prev, "--quit");
  return true;
}
// Palette: choose an engine; one that is not installed is installed first (a venv and the model
// under data/agent-footer/asr/<id>; local models are large downloads).
async function chooseEngine(id) {
  const list = await loadEngineList(true);
  const info = list.find((e) => e.id === id);
  const name = ENGINES[id] ?? id;
  if (!info) { notify({ title: "Dictation", body: `${name}: unknown engine`, level: "error" }); return; }
  if (!info.supported) { notify({ title: "Dictation", body: `${name} is not available here: ${info.reason ?? "unsupported"}`, level: "error" }); return; }
  if (!info.installed) {
    if (installing) {
      if (installing.id !== id) notify({ title: "Dictation", body: `Wait: ${ENGINES[installing.id]} is still installing`, level: "info" });
      return;
    }
    notify({ title: "Dictation", body: `Installing ${name}${info.size_hint ? ` (${info.size_hint})` : ""}. Dictation keeps working meanwhile.`, level: "info", timeout: 8000 });
    const promise = (async () => {
      const r = await exec(python ?? "python3", ["-I", `${appHome()}/mods/agent-footer/asr_engines.py`, "install", id], { timeout: 3600000 });
      const steps = r.stdout.trim().split("\n").map((l) => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
      const last = steps[steps.length - 1];
      if (r.code !== 0 || last?.step !== "done") throw new Error(last?.message || r.stderr.trim().split("\n").pop() || "install failed");
    })();
    installing = { id, promise };
    try {
      await promise;
    } catch (e) {
      notify({ title: "Dictation", body: `${name} was not installed: ${String(e?.message ?? e)}`, level: "error" });
      return;
    } finally {
      installing = null;
    }
    await loadEngineList(true);
  }
  if (info.needs_key_env) notify({ title: "Dictation", body: `${name} sends your audio to its cloud service and reads the key from $${info.needs_key_env}.`, level: "info", timeout: 8000 });
  if (await setEngine(id)) notify({ title: "Dictation", body: `Recognition: ${name}`, level: "info" });
}
// Footer button: the next installed engine.
async function nextEngine() {
  const list = (await loadEngineList()).filter((e) => e.installed && e.supported);
  const i = list.findIndex((e) => e.id === engine);
  const next = list[(i + 1) % list.length]?.id ?? "apple";
  await setEngine(next);
}

// Keys go through keyd.py (a terminal attachment, like the window's own typing): instant and in
// order. `hc keys` would wait ~3 s after the person's last key. Fallback: hc keys.
const keydDir = () => `${appHome()}/data/agent-footer/keyd`;
let keydStarting = null;
function startKeyd() {
  if (keydStarting) return keydStarting;
  keydStarting = (async () => {
    for (const p of [python, ...PYTHONS].filter(Boolean)) {
      try { await exec(p, ["-I", `${appHome()}/mods/agent-footer/keyd.py`, "--daemon"], { timeout: 3000 }); break; } catch {}
    }
  })().finally(() => { keydStarting = null; });
  return keydStarting;
}
async function typeKeys(address, key, count = 1) {
  try {
    const r = await exec("/bin/sh", ["-c", '[ -p "$4" ] || exit 3; printf "%s %s %s\\n" "$1" "$2" "$3" > "$4"',
      "sh", address, key, String(count), `${keydDir()}/in`], { timeout: 400 });
    if (r.code === 0) return;
  } catch {}
  startKeyd();
  if (key !== "warm") await hc(["keys", address, ...Array(count).fill(key)]).catch(() => {});
}

export default class AgentFooter extends Pane {
  init(args, cx) {
    super.init(args, cx);
    this.stats = null;
    this.error = null;
    this.reading = false;
    this.details = false;
    this.dictation = new CodexDictation(this, runDictation);
    // Demo mode for screenshots: layout/tab props {"demo": true}. Made-up stats, no core, no sessions.
    this.demo = Boolean(props()?.demo);
    if (this.demo) {
      const now = Date.now() / 1000;
      this.stats = { session: "4f2c9a1e-7b3d-4e8a-9c21-5d6e7f8a9b0c", model: "claude-opus-5-5", effort: "high",
        tokens: 182400, context: 37, input: 151200, output: 18300, cached: 1240000, reasoning: 12900 };
      this.limits = { plan: "Max", windows: [{ key: "5h", used: 42, resets_at: now + 2 * 3600 + 900 },
        { key: "week", used: 18, resets_at: now + 3 * 86400 }] };
      this.details = true;
      cx.spawn(async (cx) => { await loadEngine(); cx.notify(); });
      return;
    }
    if (checking()) return;
    cx.spawn(async (cx) => { await loadEngine(); cx.notify(); });
    cx.timer.every(2000, (cx) => this.refresh(cx));
    cx.timer.every(50, () => { try { guardFocus(); } catch (e) { console.log("agent-footer: focus", String(e?.message ?? e)); } });
    cx.timer.every(700, () => { try { this.placeChildren(); } catch (e) { console.log("agent-footer: splits", String(e?.message ?? e)); } });
    this.refresh(cx);
    // Optional hotkey: bind "agent-footer.voice" in keys.json (toggle; keys have no release event).
    cx.spawn(async (cx) => {
      for (;;) {
        const command = await nextCommand();
        if (command.startsWith("engine-")) {   // from the command palette
          const id = command.slice("engine-".length);
          if (!chosen.has(command)) {          // every footer copy hears it; the first one acts
            chosen.add(command);
            try { await chooseEngine(id); } finally { setTimeout(() => chosen.delete(command), 1500); }
          }
          cx.notify();
          continue;
        }
        if (focused()?.pane !== props()?.pane) continue;
        if (command === "voice") this.voiceKey(cx);
        else if (command === "space") this.spaceKey(cx);
        else if (command === "escape") this.escapeKey(cx);
        else if (command === "enter") this.enterKey(cx);
      }
    });
  }

  target() {
    if (this.demo) return { address: "t1", program: { key: "claude" }, report: { app: "claude-code" }, title: "demo" };
    const address = props()?.terminal;
    const terminal = terminals().find((t) => t.address === address);
    return agentOf(terminal) ? terminal : null;
  }

  // Helpers of the person's own session (any depth) go into a grid to its right: up to GRID_COLS columns of up to
  // GRID_ROWS rows, filled column by column (three stacked, then a new full-height column next to the session); the session keeps PARENT_SHARE[columns] of the width. Only agents get panes —
  // plain programs (tests, watchers, scripts) stay in the sidebar tree. More helpers than cells wait for a free cell.
  placeChildren() {
    const me = this.me();
    const mine = props()?.terminal;
    if (!me || !mine || me.tab !== focused()?.tab || !window()?.visible) return;
    const all = terminals();
    const byAddr = new Map(all.map((t) => [t.address, t]));
    if (byAddr.get(mine)?.parent) return;          // only the root session arranges the grid
    const shown = panes().filter((p) => p.tab === me.tab);
    const paneOf = new Map(shown.filter((p) => p.terminal).map((p) => [p.terminal, p.pane]));
    // forget cells whose helper is gone or whose pane was closed
    this.grid = (this.grid ?? []).map((col) => col.filter((a) => paneOf.has(a) && byAddr.get(a)?.state === "live"))
      .filter((col) => col.length);
    if (this.pendingChild) {
      if (paneOf.has(this.pendingChild)) {
        const { col } = this.pendingSlot;
        if (col < 0) this.grid.unshift([this.pendingChild]);   // a new column, next to the session
        else this.grid[col].push(this.pendingChild);
        this.pendingChild = null;
        this.settle = { tries: 0, at: Date.now() + 500 };
      } else if (Date.now() - this.pendingSince > 2500) {   // the window didn't know it yet: try again
        const tries = (this.childTries[this.pendingChild] = (this.childTries[this.pendingChild] ?? 0) + 1);
        if (tries < 4) placedChildren.delete(this.pendingChild);
        this.pendingChild = null;
      } else return;
    }
    this.equalizeGrid(byAddr, paneOf, me);
    if (this.pendingChild) return;
    this.childTries ??= {};
    const descends = (t) => { for (let p = t.parent, n = 0; p && n < 8; p = byAddr.get(p)?.parent, n++) if (p === mine) return true; return false; };
    const inGrid = new Set(this.grid.flat());
    const kid = all.find((t) => t.state === "live" && agentOf(t) && descends(t) && !paneOf.has(t.address) &&
      !inGrid.has(t.address) && !placedChildren.has(t.address) && Date.now() - (t.created_ms ?? 0) > 1000);
    if (!kid) return;
    // next cell, column by column: the first column with room gets one more row; when all are full, a new
    // full-height column opens to the right
    let col = this.grid.findIndex((c) => c.length < GRID_ROWS), anchor, place;
    if (col >= 0) {
      anchor = paneOf.get(this.grid[col].at(-1));
      place = "down";
    } else if (this.grid.length < GRID_COLS) {
      // Only the session spans the full height: split it, so the new column sits between it and the older ones.
      col = -1;
      anchor = me.pane;
      place = "right";
    } else return;
    placedChildren.add(kid.address);
    const back = focused()?.pane;
    focusGuards.set(kid.address, Date.now() + 20000);
    run("pane.focus", { pane: anchor });
    run("terminal.keep", { terminal: kid.address, place });
    if (back) run("pane.focus", { pane: back });
    this.pendingChild = kid.address;
    this.pendingSlot = { col };
    this.pendingSince = Date.now();
  }

  // Splits halve panes; move one border per tick toward: session = PARENT_SHARE of the width, equal columns,
  // equal rows in each column. Sizes come in cells only, so the step is estimated and checked again next tick.
  equalizeGrid(byAddr, paneOf, me) {
    const st = this.settle;
    if (!st || Date.now() < st.at || !this.grid.length) return;
    if (st.tries > 16) { this.settle = null; return; }
    const cols = (a) => byAddr.get(a)?.cols ?? 0, rows = (a) => byAddr.get(a)?.rows ?? 0;
    const mineCols = cols(props()?.terminal);
    const widths = this.grid.map((c) => cols(c[0]));
    const total = mineCols + widths.reduce((x, y) => x + y, 0);
    const share = PARENT_SHARE[Math.min(this.grid.length, PARENT_SHARE.length) - 1];
    const wantMain = Math.round(total * share), wantCol = Math.round((total - wantMain) / this.grid.length);
    const move = (pane, direction, cells, px) => {
      run("pane.resize", { pane, direction, px: Math.max(8, Math.round(cells * px)) });
      this.settle = { tries: st.tries + 1, at: Date.now() + 450 };
    };
    // session | first column
    let d = wantMain - mineCols;
    if (Math.abs(d) > 2) return d > 0 ? move(me.pane, "right", d, CELL_PX) : move(paneOf.get(this.grid[0][0]), "left", -d, CELL_PX);
    // column k | column k+1
    for (let k = 0; k < this.grid.length - 1; k++) {
      d = wantCol - widths[k];
      if (Math.abs(d) > 2) return d > 0 ? move(paneOf.get(this.grid[k][0]), "right", d, CELL_PX)
        : move(paneOf.get(this.grid[k + 1][0]), "left", -d, CELL_PX);
    }
    // row j | row j+1 inside each column
    for (const c of this.grid) {
      if (c.length < 2) continue;
      const h = c.map(rows), want = Math.round(h.reduce((x, y) => x + y, 0) / c.length);
      for (let j = 0; j < c.length - 1; j++) {
        d = want - h[j];
        if (Math.abs(d) > 1) return d > 0 ? move(paneOf.get(c[j]), "down", d, ROW_PX) : move(paneOf.get(c[j + 1]), "up", -d, ROW_PX);
      }
    }
    this.settle = null;                                     // all within a cell or two
  }

  codexTarget() {
    const terminal = this.target();
    return agentOf(terminal) === "codex" ? terminal : null;
  }

  refresh(cx) {
    if (this.demo) return;
    const terminal = this.target();
    if (!terminal || !LOCAL.test(terminal.address) || this.reading || !window()?.visible || this.me()?.tab !== focused()?.tab) return;
    this.reading = true;
    cx.spawn(async (cx) => {
      try {
        const stats = await amctl(["usage", "--terminal", terminal.address]);
        if (stats.terminal !== this.target()?.address) return;
        this.stats = stats.error ? null : stats;
        this.limits = stats.limits ?? null;
        this.error = stats.error ?? null;
      } catch (e) {
        this.error = String(e.message ?? e);
      } finally {
        this.reading = false;
        cx.notify();
      }
    });
  }

  // ---- dictation controls: hold = push-to-talk, short press = on/off ---------------
  // Mouse: press starts; release after 400 ms stops (held), sooner leaves it on (tap).
  micDown(cx) {
    if (this.demo) { notify({ title: "Dictation", body: "demo", level: "info", timeout: 2000 }); return; }
    const terminal = this.target();
    if (!terminal) return;
    if (this.dictation.active(terminal)) { this.dictation.toggle(cx, terminal); return; }
    this.dictation.toggle(cx, terminal);
    this.micHeldSince = Date.now();
  }

  micUp(cx) {
    if (this.micHeldSince == null) return;
    const held = Date.now() - this.micHeldSince;
    this.micHeldSince = null;
    const terminal = this.target();
    if (held > 400 && terminal && this.dictation.active(terminal)) this.dictation.toggle(cx, terminal);
  }

  // Keyboard (bind "agent-footer.voice", e.g. ctrl-space): Herdr sends no key-up, but a held key
  // repeats. Repeats keep it recording; when they stop, it stops. One short press toggles.
  voiceKey(cx) {
    const terminal = this.target();
    if (!terminal) return;
    const now = Date.now();
    const key = this.keyHold;
    if (key && now - key.last < (key.repeats ? 250 : 700)) { key.last = now; key.repeats += 1; return; }
    if (this.dictation.active(terminal)) { this.keyHold = null; this.dictation.toggle(cx, terminal); return; }
    this.dictation.toggle(cx, terminal);
    const hold = { first: now, last: now, repeats: 0 };
    this.keyHold = hold;
    const check = (cx) => {
      if (this.keyHold !== hold) return;
      const quiet = Date.now() - hold.last;
      if (hold.repeats > 0 && quiet > 260) {        // released after holding
        this.keyHold = null;
        const t = this.target();
        if (t && this.dictation.active(t)) this.dictation.toggle(cx, t);
        return;
      }
      if (hold.repeats === 0 && quiet > 900) { this.keyHold = null; return; }   // a tap: stays on
      cx.timer.after(80, check);
    };
    cx.timer.after(80, check);
  }

  // Space: typed as usual; auto-repeat (two presses < 150 ms apart) means held: the spaces
  // typed so far are erased and dictation runs until the repeats stop (key released).
  spaceKey(cx) {
    const address = focused()?.terminal ?? props()?.terminal;
    const terminal = this.target();
    if (!address) return;
    if (!terminal || terminal.address !== address || !LOCAL.test(address)) { typeKeys(address, "space"); return; }
    const now = Date.now();
    const h = this.spaceHold;
    if (h?.started) { h.last = now; return; }
    if (h && now - h.last < 700) {
      const gap = now - h.last;
      h.last = now;
      if (gap >= 150) { h.sent += 1; typeKeys(address, "space"); return; }
      h.started = true;
      cx.spawn(async (cx) => {
        if (h.sent) await typeKeys(address, "backspace", h.sent);
        if (this.spaceHold !== h) return;
        if (!this.dictation.active(terminal)) this.dictation.toggle(cx, terminal);
        const check = (cx) => {
          if (this.spaceHold !== h) return;
          if (Date.now() - h.last > 300) {      // repeats stopped: released
            this.spaceHold = null;
            const t = this.target();
            if (t && this.dictation.active(t)) this.dictation.toggle(cx, t);
            return;
          }
          cx.timer.after(60, check);
        };
        cx.timer.after(60, check);
      });
      return;
    }
    this.spaceHold = { last: now, sent: 1, started: false };
    typeKeys(address, "space");
  }

  // Enter while dictating: stop, wait until the last phrase is in the input, then submit.
  enterKey(cx) {
    const address = focused()?.terminal ?? props()?.terminal;
    const terminal = this.target();
    const recording = this.dictation.recording;
    if (!terminal || terminal.address !== address || !recording || this.dictation.phase(terminal) === "idle") {
      if (address) typeKeys(address, "enter");
      return;
    }
    if (this.submitting === recording) return;
    this.submitting = recording;
    this.keyHold = null;
    this.spaceHold = null;
    if (this.dictation.active(terminal)) this.dictation.toggle(cx, terminal);
    const started = Date.now();
    const wait = (cx) => {
      if (this.dictation.recording === recording && Date.now() - started < 20000) { cx.timer.after(80, wait); return; }
      this.submitting = null;
      typeKeys(address, "enter");
      cx.notify();
    };
    cx.timer.after(80, wait);
  }

  // Escape while dictating: stop dictation (the text stays), the agent never sees the key.
  escapeKey(cx) {
    const address = focused()?.terminal ?? props()?.terminal;
    const terminal = this.target();
    if (terminal && terminal.address === address && this.dictation.active(terminal)) {
      this.keyHold = null;
      this.spaceHold = null;
      this.dictation.toggle(cx, terminal);
      return;
    }
    if (address) typeKeys(address, "escape");
  }

  async close() {
    // Pane closed or app quitting: never leave a microphone on.
    await Promise.allSettled([this.dictation.close()]);
  }

  // ---- view ------------------------------------------------------------------------
  render(cx) {
    // Space push-to-talk only where it makes sense: the focused pane's instance decides.
    const f = focused();
    if (!checking() && f?.pane && f.pane === props()?.pane) {
      const t = terminals().find((x) => x.address === f.terminal);
      const agentHere = Boolean(t && agentOf(t) && LOCAL.test(t.address));
      bindSpace(agentHere);
      bindKey("escape", agentHere && this.dictation.active(t));
      bindKey("enter", agentHere && (this.dictation.phase(t) !== "idle" || Boolean(this.submitting)));
      if (agentHere && this.warmed !== t.address) {   // open the input channel before the first space
        this.warmed = t.address;
        startKeyd().then(() => typeKeys(t.address, "warm", 0));
      }
    }
    const terminal = this.target();
    if (!terminal && !checking()) return super.render(cx);
    const t = theme();
    const s = this.stats;
    const local = LOCAL.test(terminal?.address ?? "");
    const codex = agentOf(terminal) === "codex";
    const phase = this.dictation.phase(terminal);
    const codexReady = Boolean(codexSession(terminal));
    const micEnabled = codexReady && phase !== "finishing";
    const pct = s?.context;
    const lim = this.limits ?? null;
    const width = this.width ?? Infinity;
    const fits = (part) => width >= HIDE_BELOW[part];
    const limits = (lim?.windows ?? []).filter((w) => !w.expired && fits(w.key === "5h" ? "5h" : "week"));
    const barColor = pct == null ? t.dim : pct >= 90 ? t.blocked : pct >= 70 ? t.working : t.accent;
    const active = phase === "listening" || phase === "recording" || phase === "starting";
    const why = !local ? "Stats are available for local sessions only" : this.error ?? (s ? null : "No token data yet");
    const tip = s ? [
      `Session ${s.session}${s.matched_by && s.matched_by !== "session-id" ? " (matched by thread name)" : ""}`,
      `Model ${s.model ?? "—"}${s.effort ? ` · ${s.effort}` : ""}`,
      `Tokens ${full(s.tokens)} · Context ${pct == null ? "—" : `${pct}%`}`,
      ...(lim?.windows ?? []).filter((w) => !w.expired).map((w) => `${LIMIT_NAME[w.key] ?? w.key}: ${Math.round(w.used ?? 0)}% used, resets ${untilReset(w.resets_at)}`),
      `Input ${full(s.input)} · Output ${full(s.output)} · Cached ${full(s.cached)}${s.reasoning != null ? ` · Reasoning ${full(s.reasoning)}` : ""}`,
      `Context ${full(s.context_tokens)} / ${full(s.window)}${s.window_inferred ? " (window estimated)" : ""}`,
    ].join("\n") : why ?? "";
    const micLabel = !codexReady
      ? "Codex dictation needs the Session ID in the local session title"
      : ({ idle: "Hold to dictate, release to stop. Click to toggle. Cmd+Space does the same from the keyboard",
        starting: "Starting dictation…", recording: "Speak: text appears in the input. Release or click to stop",
        finishing: "Recognizing…" }[phase] ?? "Dictation");
    const progress = { starting: "Starting…", recording: "Recording…", listening: "● rec",
      finishing: "Recognizing…", stopping: "processing", error: "error" }[phase];

    const p = this.me();
    return h_flex().id("agent-footer").size_full()
      .on_size_change((size, cx) => {
        const w = size.width / (Number(settings()?.zoom) || 1);
        if (Math.abs(w - (this.width ?? 0)) >= 1) { this.width = w; cx.notify(); }
      }).px(10).gap(8).items_center().justify_between()
      .on_hover((hovered, cx) => { this.hovered = hovered; cx.notify(); })
      .bg(t.background).border_t(1).border_color(t.border).text_size(11)
      .on_window_mouse_up("left", (_e, cx) => this.micUp(cx))
      .when(Boolean(p), (el) => el.child(h_flex().id("agent-footer-pane").flex_shrink_1().min_w(0).gap(8).items_center().text_size(12)
        .cursor_pointer().on_click(() => run("pane.focus", { pane: p.pane }))
        .children(this.lead(t, p))))
      .when(Boolean(p), (el) => el.child(div().flex_none().w(1).h(14).bg(t.border)))
      .when(Boolean(s?.model) && fits("model"), (el) => el
        .child(div().id("agent-footer-model").flex_none().text_color(t.muted)
          .tooltip(`Model ${s.model}${s.effort ? `\nEffort ${s.effort}` : ""}`)
          .child(`${prettyModel(s.model)}${s.effort ? ` · ${s.effort}` : ""}`))
        .child(div().flex_none().w(1).h(14).bg(t.border)))
      .child(h_flex().id("agent-footer-usage").flex_grow_1().flex_shrink_0().gap(8).items_center().cursor_pointer()
        .tooltip(tip)
        .on_click((_e, cx) => { cx.stop_propagation(); this.details = !this.details; cx.notify(); })
        .when(fits("tokens"), (el) => el.child(div().flex_none().text_color(t.muted).child(`${fmt(s?.tokens)} tokens`)))
        .when(fits("context"), (el) => el.child(div().flex_none().text_color(pct == null ? t.dim : barColor).child(pct == null ? "—" : `${pct}%${s?.window_inferred ? "≈" : ""}`)))
        .when(limits.length > 0, (el) => el.child(h_flex().flex_none().gap(8).items_center()
          .children(limits.map((w) => limitDot(t, w, lim)))))
        .when(this.details && Boolean(s), (el) => el.child(div().min_w(0).truncate().text_color(t.dim)
          .child(`in ${fmt(s.input)} · out ${fmt(s.output)} · cache ${fmt(s.cached)}${s.reasoning ? ` · reasoning ${fmt(s.reasoning)}` : ""} · ${s.model ?? ""} · ${String(s.session).slice(0, 8)}`)))
        )
      .child(h_flex().flex_none().gap(6).items_center()
        .when(this.hovered && Boolean(p), (el) => el.children(this.buttons(t, p)))
        .when((this.hovered || this.details) && engine != null && codexReady, (el) => el.child(
          div().id("agent-footer-engine").px(6).h(20).flex().items_center().rounded(5).cursor_pointer()
            .text_color(t.dim).hover((st) => st.bg(t.hover).text_color(t.foreground))
            .tooltip(`Recognition: ${ENGINES[engine] ?? engine}${engineInfo(engine)?.kind === "cloud" ? " (cloud: audio goes to its service)" : engine === "apple" ? " (built into macOS)" : " (local model)"}`
              + `${installing ? `\nInstalling ${ENGINES[installing.id]}…` : ""}\nClick: next installed engine. All engines: command palette, "Dictation:"`)
            .on_click((_e, cx) => { cx.stop_propagation(); cx.spawn(async (cx) => { await nextEngine(); cx.notify(); }); })
            .child(`${ENGINES[engine] ?? engine}${installing ? " …" : ""}`)))
        .when(Boolean(progress) && phase !== "error", (el) => el.child(div().text_color(active ? t.accent : t.dim).child(progress)))
        .child(h_flex().id("agent-footer-mic").relative().size(24).items_center().justify_center().rounded(5)
          .text_color(active ? t.accent : micEnabled ? t.muted : t.dim)
          .when(active, (el) => el.bg(t.selected).child(div().absolute().size(24).rounded(5).border(1).border_color(t.accent).loop("opacity", { from: 0.25, to: 1, period: 1100 })))
          .accessibility_label(micLabel)
          .tooltip(micLabel)
          .when(micEnabled, (el) => el.cursor_pointer().hover((st) => st.bg(t.hover)))
          .when(micEnabled, (el) => el
            .on_mouse_down("left", (_e, cx) => { cx.stop_propagation(); this.micDown(cx); })
            .on_mouse_up("left", (_e, cx) => { cx.stop_propagation(); this.micUp(cx); }))
          .child(svg(MIC).size(15))));
  }
}
