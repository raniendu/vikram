import React, { useEffect, useRef, useState } from "react";
import { X } from "@phosphor-icons/react";
import { api } from "./api";

function Dialog({ title, close, children }) {
  const element = useRef(null);
  useEffect(() => {
    const dialog = element.current;
    dialog.showModal();
    dialog.querySelector("input")?.focus();
    return () => dialog.close();
  }, []);
  return (
    <dialog ref={element} onCancel={close} aria-labelledby="form-heading">
      <div className="dialog-head">
        <h2 id="form-heading">{title}</h2>
        <button
          className="icon-button"
          onClick={close}
          aria-label="Close dialog"
        >
          <X />
        </button>
      </div>
      {children}
    </dialog>
  );
}

function AgentSelect({ agents, value, onChange }) {
  return (
    <label>
      Agent
      <select required value={value} onChange={(e) => onChange(e.target.value)}>
        {agents.map((a) => (
          <option key={a.name}>{a.name}</option>
        ))}
      </select>
    </label>
  );
}

export function SessionForm({ agents, initialAgent, close, saved }) {
  const [agent, choose] = useState(initialAgent || agents[0]?.name || "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e) {
    e.preventDefault();
    const title = new FormData(e.currentTarget).get("title").trim();
    setBusy(true);
    setError("");
    try {
      const row = await api("sessions", {
        method: "POST",
        body: { agent, title },
      });
      await saved(row);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title="New session" close={close}>
      <form onSubmit={submit}>
        <label>
          Session name
          <input
            name="title"
            autoFocus
            required
            maxLength={160}
            placeholder="Release checklist"
          />
        </label>
        <AgentSelect agents={agents} value={agent} onChange={choose} />
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button className="primary" disabled={busy}>
            Create session
          </button>
        </div>
      </form>
    </Dialog>
  );
}

export function ScheduleForm({ agents, sessions, initial, close, saved }) {
  const [agent, choose] = useState(initial?.agent || agents[0]?.name || "");
  const [target, setTarget] = useState(initial?.session_id || "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e) {
    e.preventDefault();
    const values = Object.fromEntries(new FormData(e.currentTarget));
    const body = { ...values, agent, session_id: target || null };
    setError("");
    setBusy(true);
    try {
      await api(initial ? "schedules/" + initial.id : "schedules", {
        method: initial ? "PUT" : "POST",
        body,
      });
      await saved();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title={initial ? "Edit schedule" : "New schedule"} close={close}>
      <form onSubmit={submit}>
        <label>
          Schedule name
          <input
            name="title"
            autoFocus
            required
            maxLength={160}
            defaultValue={initial?.title}
            placeholder="Morning checklist"
          />
        </label>
        <div className="pair">
          <AgentSelect
            agents={agents}
            value={agent}
            onChange={(v) => {
              choose(v);
              setTarget("");
            }}
          />
          <label>
            Session
            <select value={target} onChange={(e) => setTarget(e.target.value)}>
              <option value="">Start a fresh session</option>
              {sessions
                .filter((s) => s.agent === agent)
                .map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.title}
                  </option>
                ))}
            </select>
          </label>
        </div>
        <label>
          Prompt
          <textarea
            name="prompt"
            rows={3}
            required
            maxLength={64000}
            defaultValue={initial?.prompt}
          />
        </label>
        <div className="pair">
          <label>
            Start time
            <input
              type="datetime-local"
              name="start"
              required
              defaultValue={initial?.start?.slice(0, 16)}
            />
          </label>
          <label>
            Frequency
            <select
              name="frequency"
              defaultValue={initial?.frequency || "once"}
            >
              {["once", "daily", "weekdays", "weekly"].map((f) => (
                <option key={f} value={f}>
                  {f[0].toUpperCase() + f.slice(1)}
                </option>
              ))}
            </select>
          </label>
        </div>
        <label>
          Time zone
          <input
            name="zone"
            required
            defaultValue={
              initial?.zone ||
              Intl.DateTimeFormat().resolvedOptions().timeZone ||
              "UTC"
            }
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button className="primary" disabled={busy}>
            Save schedule
          </button>
        </div>
      </form>
    </Dialog>
  );
}
