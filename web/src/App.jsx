import React, { useCallback, useEffect, useState } from "react";
import {
  CalendarBlank,
  CaretRight,
  ChatCircle,
  Lightning,
  List,
  Pause,
  PencilSimple,
  Play,
  Plus,
  Stack,
  X,
} from "@phosphor-icons/react";
import { api, dateLabel } from "./api";
import { Chat } from "./Chat";
import { ScheduleForm, SessionForm } from "./Forms";

const pages = {
  sessions: ChatCircle,
  schedules: CalendarBlank,
  agents: Stack,
  skills: Lightning,
};
const cap = (s) => s[0].toUpperCase() + s.slice(1);
const route = () => window.location.hash.slice(1).split("/");
const navigate = (page, id) => {
  window.location.hash = page + (id ? "/" + id : "");
};

function Schedules({ rows, edit, refresh, onError }) {
  const [open, setOpen] = useState(null);
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  async function toggle(row) {
    try {
      await api("schedules/" + row.id, {
        method: "PATCH",
        body: { enabled: !row.enabled },
      });
      await refresh();
    } catch (err) {
      onError(err.message);
    }
  }
  return (
    <section className="page schedules">
      <div className="section-title">
        <h2>
          {rows.length && rows.every((r) => !r.enabled)
            ? "Schedule history"
            : "Upcoming"}
        </h2>
        <span>{zone}</span>
      </div>
      {!rows.length && (
        <p className="empty">
          Create a schedule to run a saved prompt on the server.
        </p>
      )}
      {rows.length > 0 && (
        <>
          <div className="schedule-grid columns eyebrow" aria-hidden="true">
            <span>Name</span>
            <span>Agent</span>
            <span>Frequency</span>
            <span>Next run</span>
          </div>
          {rows.map((r) => (
            <div
              className={"schedule-row " + (open === r.id ? "opened" : "")}
              key={r.id}
            >
              <button
                className="schedule-grid summary"
                aria-expanded={open === r.id}
                onClick={() => setOpen(open === r.id ? null : r.id)}
              >
                <strong>
                  <CaretRight size={17} />
                  {r.title}
                </strong>
                <span>{r.agent}</span>
                <span>{cap(r.frequency)}</span>
                <span>
                  {r.enabled && r.next_run
                    ? dateLabel(r.next_run, {
                        weekday: "short",
                        month: "short",
                        day: "numeric",
                        hour: "numeric",
                        minute: "2-digit",
                      })
                    : r.frequency === "once" && r.last_session
                      ? "Finished"
                      : "Paused"}
                </span>
              </button>
              {open === r.id && (
                <div className="schedule-details">
                  <div>
                    <h3>Prompt</h3>
                    <p>{r.prompt}</p>
                    <small>
                      {r.zone} ·{" "}
                      {r.session_id
                        ? "Continue existing session"
                        : "Start a fresh session"}
                    </small>
                  </div>
                  <div className="actions">
                    {r.last_session && (
                      <a
                        className="text-link"
                        href={"#sessions/" + r.last_session}
                      >
                        Open last session
                      </a>
                    )}
                    <button onClick={() => edit(r)}>
                      <PencilSimple /> Edit schedule
                    </button>
                    <button onClick={() => toggle(r)}>
                      {r.enabled ? <Pause /> : <Play />}
                      {r.enabled ? "Pause" : "Resume"}
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))}
        </>
      )}
    </section>
  );
}

function Catalog({ page, agents, skills, start }) {
  const isAgents = page === "agents";
  const entries = isAgents ? agents : skills;
  return (
    <section className="page catalog">
      <div className="section-title">
        <h2>{isAgents ? "Installed agents" : "Available skills"}</h2>
      </div>
      {!entries.length && (
        <p className="empty">
          {isAgents
            ? "No agents available."
            : "No model-invocable skills found."}
        </p>
      )}
      {entries.map((row) => (
        <details key={row.name}>
          <summary>
            <CaretRight size={18} />
            <strong>{row.name}</strong>
            <span>{row.description}</span>
          </summary>
          {isAgents ? (
            <div className="agent-detail">
              <dl>
                {Object.entries({
                  Provider: row.provider,
                  Model: row.model,
                  Tools: row.allowed_tools?.join(", ") || "None",
                  Delegates: row.delegates?.join(", ") || "None",
                  Skills: row.skills ? "Enabled" : "Disabled",
                }).map(([k, v]) => (
                  <React.Fragment key={k}>
                    <dt>{k}</dt>
                    <dd>{v}</dd>
                  </React.Fragment>
                ))}
              </dl>
              <button onClick={() => start(row.name)}>
                <Plus /> New session
              </button>
            </div>
          ) : (
            <p>{row.description}</p>
          )}
        </details>
      ))}
    </section>
  );
}

export function App() {
  const [location, setLocation] = useState(route);
  const page = Object.hasOwn(pages, location[0]) ? location[0] : "sessions";
  const [sessions, setSessions] = useState([]);
  const [agents, setAgents] = useState([]);
  const [skills, setSkills] = useState([]);
  const [schedules, setSchedules] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [detail, setDetail] = useState(null);
  const [modal, setModal] = useState(null);
  const [error, setError] = useState("");
  const [menu, setMenu] = useState(false);
  const sid = location[1] || sessions[0]?.id;
  useEffect(() => {
    if (page === "sessions" && !location[1] && sid) {
      window.history.replaceState(null, "", "#sessions/" + sid);
      setLocation(route());
    }
  }, [page, location, sid]);
  const current = page === "sessions" && detail?.id === sid ? detail : null;
  const refresh = useCallback(async () => {
    const [sessionRows, scheduleRows] = await Promise.all([
      api("sessions"),
      api("schedules"),
    ]);
    setSessions(sessionRows);
    setSchedules(scheduleRows);
  }, []);
  useEffect(() => {
    const change = () => {
      setLocation(route());
      setMenu(false);
      setError("");
    };
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  useEffect(() => {
    let live = true;
    let initialized = false;
    async function load() {
      try {
        const [a] = await Promise.all([api("agents"), refresh()]);
        if (live) {
          setAgents(a);
          setLoaded(true);
          initialized = true;
        }
      } catch (e) {
        if (live) setError(e.message);
      }
    }
    load();
    const timer = setInterval(() => {
      if (document.hidden) return;
      if (initialized) refresh().catch((e) => live && setError(e.message));
      else load();
    }, 6500);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [refresh]);
  useEffect(() => {
    if (page !== "skills") return;
    let live = true;
    api("skills")
      .then((r) => live && setSkills(r))
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [page]);
  useEffect(() => {
    if (page !== "sessions" || !sid) return;
    let live = true,
      timer;
    async function poll() {
      try {
        const row = await api("sessions/" + sid);
        if (!live) return;
        setDetail((previous) => {
          // A GET may have started just before a POST added another prompt.
          if (
            previous?.id === row.id &&
            previous.turns.length > row.turns.length
          )
            return previous;
          return row;
        });
        timer = setTimeout(
          poll,
          row.turns.some((t) => ["queued", "running"].includes(t.status))
            ? 800
            : 2200,
        );
      } catch (e) {
        if (live) {
          setError(e.message);
          timer = setTimeout(poll, 4000);
        }
      }
    }
    poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [page, sid]);
  const go = (p, id) => {
    setMenu(false);
    navigate(p, id);
  };
  const start = (agent) => {
    setMenu(false);
    setModal({ type: "session", agent });
  };
  const title = page === "sessions" ? current?.title || "Sessions" : cap(page);
  useEffect(() => {
    document.title = title + " · Vikram";
  }, [title]);
  return (
    <div className="app">
      {menu && (
        <button
          className="backdrop"
          aria-label="Close navigation"
          onClick={() => setMenu(false)}
        />
      )}
      <aside className={"sidebar " + (menu ? "visible" : "")}>
        <div className="brand">
          Vikram
          <button
            className="mobile icon-button"
            aria-label="Close navigation"
            onClick={() => setMenu(false)}
          >
            <X />
          </button>
        </div>
        <h3>Commands</h3>
        <nav className="commands" aria-label="Commands">
          {Object.entries(pages).map(([p, Icon]) => (
            <a
              key={p}
              href={"#" + p}
              aria-current={p === page ? "page" : undefined}
              className={p === page ? "selected" : ""}
              onClick={() => setMenu(false)}
            >
              <Icon />
              {cap(p)}
            </a>
          ))}
        </nav>
        <div className="side-heading">
          <h3>All sessions</h3>
          <button
            className="primary small"
            onClick={() => start()}
            disabled={!agents.length}
          >
            <Plus /> New session
          </button>
        </div>
        <nav className="saved" aria-label="Saved sessions">
          {sessions.map((s) => (
            <a
              key={s.id}
              href={"#sessions/" + s.id}
              className={page === "sessions" && s.id === sid ? "selected" : ""}
              onClick={() => setMenu(false)}
            >
              <ChatCircle />
              <span>
                {s.title}
                <small>{s.agent}</small>
              </span>
            </a>
          ))}
        </nav>
      </aside>
      <main>
        <header>
          <div className="title-group">
            <button
              className="mobile icon-button"
              aria-label="Open navigation"
              onClick={() => setMenu(true)}
            >
              <List />
            </button>
            <div>
              <h1>{title}</h1>
              {current && <p>{current.agent}</p>}
            </div>
          </div>
          <div className="header-end">
            {current && (
              <time className="eyebrow">
                {dateLabel(current.created, {
                  month: "short",
                  day: "numeric",
                  year: "numeric",
                })}
              </time>
            )}
            {page === "schedules" && (
              <button
                className="primary"
                onClick={() => setModal({ type: "schedule" })}
                disabled={!agents.length}
              >
                <Plus /> New schedule
              </button>
            )}
          </div>
        </header>
        {error && (
          <div role="alert" className="alert">
            {error}
            <button onClick={() => setError("")} aria-label="Dismiss error">
              <X />
            </button>
          </div>
        )}
        {page === "sessions" &&
          (current ? (
            <Chat
              key={sid}
              session={current}
              update={(r) => {
                if (r.id === sid) setDetail(r);
              }}
              onError={setError}
            />
          ) : (
            <div className="welcome">
              {!loaded || sid ? (
                <p>Loading session…</p>
              ) : (
                <>
                  <h2>Start a session.</h2>
                  <p>Choose an agent and give your conversation a name.</p>
                  <button className="primary" onClick={() => start()}>
                    <Plus /> New session
                  </button>
                </>
              )}
            </div>
          ))}
        {page === "schedules" && (
          <Schedules
            rows={schedules}
            edit={(initial) => setModal({ type: "schedule", initial })}
            refresh={refresh}
            onError={setError}
          />
        )}
        {["agents", "skills"].includes(page) && (
          <Catalog page={page} agents={agents} skills={skills} start={start} />
        )}
      </main>
      {modal?.type === "session" && (
        <SessionForm
          agents={agents}
          initialAgent={modal.agent}
          close={() => setModal(null)}
          saved={async (row) => {
            setDetail(row);
            setSessions((items) => [
              row,
              ...items.filter((s) => s.id !== row.id),
            ]);
            setModal(null);
            go("sessions", row.id);
          }}
        />
      )}
      {modal?.type === "schedule" && (
        <ScheduleForm
          agents={agents}
          sessions={sessions}
          initial={modal.initial}
          close={() => setModal(null)}
          saved={async () => {
            await refresh();
            setModal(null);
          }}
        />
      )}
    </div>
  );
}
