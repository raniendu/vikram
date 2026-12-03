import React, { useEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import {
  ArrowUp,
  Check,
  Circle,
  CopySimple,
  FileText,
  Minus,
  Plus,
  TerminalWindow,
} from "@phosphor-icons/react";
import { api } from "./api";

function CodeBlock({ children }) {
  const code = useRef(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(code.current.innerText);
      setCopied(true);
    } catch {
      setError(true);
    }
  }
  return (
    <div className="codeblock">
      <pre ref={code}>{children}</pre>
      <button title="Copy code" aria-label="Copy code" onClick={copy}>
        {copied ? <Check /> : <CopySimple />}
      </button>
      {error && <small role="status">Select the code to copy it.</small>}
    </div>
  );
}

function Inspector({ turns }) {
  const [open, setOpen] = useState(() => window.innerWidth > 900);
  const files = [...new Set(turns.flatMap((t) => t.meta.files || []))];
  const tools = turns.flatMap((t) => t.meta.tools || []);
  return (
    <aside className={"inspector " + (open ? "expanded" : "collapsed")}>
      <button
        className="inspector-toggle"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="eyebrow">Context</span>
        {open ? <Minus size={16} /> : <Plus size={16} />}
      </button>
      {open && (
        <div className="inspector-body">
          <h3>Files used</h3>
          {files.length ? (
            files.map((f) => (
              <div className="evidence" key={f}>
                <FileText />
                {f}
              </div>
            ))
          ) : (
            <p>No file reads recorded.</p>
          )}
          <h3>Tools used</h3>
          {tools.length ? (
            tools.map((t, i) => (
              <div className="evidence" key={i}>
                <TerminalWindow />
                {t.replace(/^Tool · /, "")}
              </div>
            ))
          ) : (
            <p>No tool calls recorded.</p>
          )}
        </div>
      )}
    </aside>
  );
}

function Stats({ turns }) {
  const completed = turns.filter((t) => t.status === "completed");
  const meta = completed.at(-1)?.meta || {};
  const percent =
    meta.capacity && meta.tokens != null
      ? Math.round((100 * meta.tokens) / meta.capacity)
      : null;
  const toolCount = turns.reduce(
    (sum, t) => sum + (t.meta.tools?.length || 0),
    0,
  );
  const requests = completed.reduce(
    (sum, t) => sum + (t.meta.requests || 0),
    0,
  );
  return (
    <footer className="stats" aria-label="Session statistics">
      <div title="Last model response: reported input plus output tokens, divided by the loaded model’s context window.">
        {percent !== null && (
          <meter min="0" max="100" value={percent} aria-label="Context used" />
        )}
        Context {percent === null ? "—" : percent + "%"}
        {meta.tokens != null && (
          <span>
            {" "}
            · {meta.tokens.toLocaleString()}
            {meta.capacity ? " / " + meta.capacity.toLocaleString() : ""} tokens
          </span>
        )}
      </div>
      <div>
        {turns.length} {turns.length === 1 ? "prompt" : "prompts"}
      </div>
      <div>
        {toolCount} tool {toolCount === 1 ? "call" : "calls"}
      </div>
      <div>
        {requests} model {requests === 1 ? "request" : "requests"}
      </div>
    </footer>
  );
}

export function Chat({ session, update, onError }) {
  const { turns } = session;
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [active, setActive] = useState(null);
  const requestKey = useRef(null);
  const transcript = useRef(null);
  const pinned = useRef(true);
  const last = turns.at(-1);
  const busy =
    sending || turns.some((t) => ["queued", "running"].includes(t.status));
  useEffect(() => {
    if (pinned.current && transcript.current) {
      transcript.current.scrollTop = transcript.current.scrollHeight;
      setActive(last?.id);
    }
  }, [last?.id, last?.status]);
  async function send(e) {
    e?.preventDefault();
    if (!text.trim() || busy) return;
    setSending(true);
    requestKey.current ||= crypto.randomUUID();
    try {
      const row = await api("sessions/" + session.id, {
        method: "POST",
        body: { prompt: text.trim(), key: requestKey.current },
      });
      pinned.current = true;
      update(row);
      setText("");
      requestKey.current = null;
    } catch (err) {
      onError(err.message);
    } finally {
      setSending(false);
    }
  }
  function jump(id) {
    pinned.current = false;
    setActive(id);
    document
      .getElementById("turn-" + id)
      ?.scrollIntoView({ block: "start", behavior: "instant" });
  }
  return (
    <>
      <div className="workarea">
        <nav className="rail" aria-label="Prompt navigation">
          {turns.map((t, i) => (
            <button
              key={t.id}
              aria-current={active === t.id ? "location" : undefined}
              aria-label={
                "Jump to prompt " + (i + 1) + ": " + t.prompt.slice(0, 55)
              }
              title={t.prompt.slice(0, 100)}
              onClick={() => jump(t.id)}
            >
              <Circle size={active === t.id ? 11 : 8} weight="fill" aria-hidden="true" />
            </button>
          ))}
        </nav>
        <div
          className="transcript"
          ref={transcript}
          onScroll={(e) => {
            const el = e.currentTarget;
            pinned.current =
              el.scrollHeight - el.scrollTop - el.clientHeight < 32;
          }}
        >
          {!turns.length && (
            <div className="first-turn">
              <h2>Start the conversation.</h2>
              <p>
                Your messages and {session.agent}’s replies will appear here.
              </p>
            </div>
          )}
          {turns.map((t) => (
            <article className="turn" id={"turn-" + t.id} key={t.id}>
              <p className="user-prompt">{t.prompt}</p>
              <div className="reply">
                <strong>{session.agent}</strong>
                <div>
                  {t.status === "completed" ? (
                    <Markdown
                      skipHtml
                      disallowedElements={["img"]}
                      components={{ pre: CodeBlock }}
                    >
                      {t.output}
                    </Markdown>
                  ) : (
                    <p
                      className={t.status === "failed" ? "failure" : "waiting"}
                      role="status"
                    >
                      {t.output ||
                        (t.status === "running" ? "Running…" : "Queued…")}
                    </p>
                  )}
                </div>
              </div>
            </article>
          ))}
        </div>
        <Inspector turns={turns} />
      </div>
      <form className="composer" onSubmit={send}>
        <textarea
          aria-label={"Message " + session.agent}
          placeholder={"Message " + session.agent + "…"}
          value={text}
          maxLength={64000}
          onChange={(e) => {
            setText(e.target.value);
            requestKey.current = null;
          }}
          onKeyDown={(e) => {
            if (
              e.key === "Enter" &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing
            ) {
              e.preventDefault();
              send();
            }
          }}
        />
        <button
          className="primary send"
          disabled={!text.trim() || busy}
          title="Send prompt"
          aria-label="Send prompt"
        >
          <ArrowUp size={22} />
        </button>
      </form>
      <Stats turns={turns} />
    </>
  );
}
