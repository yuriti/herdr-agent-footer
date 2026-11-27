import { appHome, checking, focused, notify, window } from "herdr";

const LOCAL = /^t[0-9a-z]+$/;
const SESSION_SUFFIX = /(?:^| )([\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{5})(?:[\da-f]{7}|\.\.\.)$/i;

// Which session we type into: Codex by the session id in its title, Claude Code by its process ("claude").
export function codexSession(terminal) {
  if (!LOCAL.test(terminal?.address ?? "")) return null;
  const app = terminal.report?.app ?? terminal.status?.app;
  if (terminal.program?.key === "claude" || app === "claude-code") return "claude";
  return terminal.title?.match(SESSION_SUFFIX)?.[1].toLowerCase() ?? null;
}

export default class CodexDictation {
  constructor(view, run) {
    this.view = view;
    this.run = run;
    this.recording = null;
  }

  command(operation, recording) {
    return this.run(`dictation-${operation}`, recording.address, recording.prefix, appHome(), recording.ticket);
  }

  matches(recording, terminal) {
    return terminal?.address === recording.address && codexSession(terminal) === recording.prefix;
  }

  current(recording) {
    const tab = this.view.me()?.tab;
    return this.recording === recording && tab &&
      (recording.phase === "finishing" || tab === focused()?.tab) &&
      this.matches(recording, this.view.target());
  }

  phase(terminal) {
    const recording = this.recording;
    return recording && this.matches(recording, terminal) ? recording.phase : "idle";
  }

  watch(cx, recording) {
    cx.spawn(async (cx) => {
      if (this.recording !== recording) return;
      if (recording.phase !== "finishing" && (!this.current(recording) || (!window()?.visible && recording.phase === "recording"))) {
        // Switched tab or window: finish normally, so the dictated text stays in the input.
        recording.phase = "finishing";
        cx.notify();
        await this.command("stop", recording).catch(() => {});
      }

      try {
        const { state } = await this.command("status", recording);
        if (this.recording !== recording) return;
        if (state === "cancelled") {
          this.recording = null;
          cx.notify();
          return;
        }
        if ((state === "recording" || state === "finishing") &&
            recording.phase !== "finishing" && recording.phase !== state) {
          recording.phase = state;
          cx.notify();
        }
      } catch {
        // The record command reports failures. The helper expires without pulses.
      }
      if (this.recording === recording) {
        cx.timer.after(600, (cx) => this.watch(cx, recording));
      }
    });
  }

  active(terminal) {
    return Boolean(this.recording && this.matches(this.recording, terminal) && this.recording.phase !== "finishing");
  }

  stop(cx, recording) {
    if (!this.current(recording) || recording.phase === "finishing") return;
    const previous = recording.phase;
    recording.phase = "finishing";
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const { error } = await this.command("stop", recording);
        if (error) throw new Error(error);
      } catch (error) {
        if (!this.current(recording)) return;
        recording.phase = previous;
        cx.notify();
        this.warn(error);
      }
    });
  }

  toggle(cx, terminal) {
    const prefix = codexSession(terminal);
    if (!prefix || checking() || !window()?.active) return;
    if (this.recording) {
      if (this.matches(this.recording, terminal)) this.stop(cx, this.recording);
      return;
    }

    const address = terminal.address;
    const recording = {
      address, prefix, phase: "starting",
      ticket: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${address}`,
    };
    this.recording = recording;
    if (!this.current(recording)) {
      this.recording = null;
      return;
    }
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const { state, error } = await this.command("record", recording);
        if (!this.current(recording)) return;
        // Nothing recognised or a failure: stay quiet (the person asked for silence).
      } catch (error) {
        if (this.current(recording)) this.warn(error);
      } finally {
        if (this.recording === recording) {
          this.recording = null;
          cx.notify();
        }
      }
    });
    this.watch(cx, recording);
  }

  warn(error) {
    console.log("dictation:", String(error?.message ?? error));  // log only, no toast
  }

  async close() {
    const recording = this.recording;
    if (!recording) return;
    this.recording = null;
    await this.command("cancel", recording).catch(() => {});
  }
}
