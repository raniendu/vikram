"""Full-screen terminal chat for Vikram."""

import warnings
from dataclasses import dataclass, field
from time import monotonic
from typing import ClassVar

from markdown_it import MarkdownIt
from pydantic_ai import AgentStreamEvent, CancellationToken
from pydantic_ai.messages import ModelMessage
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalGroup, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Markdown, OptionList, Static, TextArea
from textual.widgets.option_list import Option
from textual.worker import Worker, WorkerState

from .agents import AgentCatalog
from .protocol import Failed, RunRequest
from .runtime import TurnCancelled, TurnCompleted, run_turn
from .turn_events import TurnEvents, display_text

_HELP = """\
Enter sends. Alt+Enter or F2 inserts a newline. Paste does not send.
Tab switches between the composer and transcript. In the transcript, use arrows, Page Up/Down, Home, or End.
Esc or Ctrl+C stops a turn. Esc closes a dialog first.
Ctrl+D quits with an empty composer while idle. Ctrl+Q stops and quits from any screen.

/help or F1: show this help
/agent: choose an agent
/new: start a fresh chat
/exit: quit

Only successful turns become context for follow-ups. Chats are not saved."""


def _markdown_parser() -> MarkdownIt:
    # Render links and image references literally; never create clickable
    # targets or interpret HTML. Fences, tables and normal formatting remain.
    return MarkdownIt("gfm-like", {"html": False, "linkify": False}).disable(
        ["link", "image", "autolink"]
    )


class Composer(TextArea):
    def on_key(self, event: events.Key) -> None:
        if event.key not in ("enter", "alt+enter", "f2"):
            return
        event.stop()
        event.prevent_default()
        if not self.read_only:
            if event.key == "enter":
                self.post_message(self.Submitted(self.text))
            else:
                self._insert("\n")

    def on_paste(self, event: events.Paste) -> None:
        event.stop()
        event.prevent_default()
        if not self.read_only:
            self._insert(display_text(event.text))

    def _insert(self, text: str) -> None:
        self.replace(text, *self.selection, maintain_selection_offset=False)

    class Submitted(Message):
        """An explicit send, not a paste or edit."""

        def __init__(self, prompt: str) -> None:
            super().__init__()
            self.prompt = prompt


class Transcript(VerticalScroll):
    def compose(self) -> ComposeResult:
        yield VerticalGroup(id="chat-rows")

    @property
    def rows(self) -> VerticalGroup:
        return self.query_one("#chat-rows", VerticalGroup)

    def on_mount(self) -> None:
        self.anchor()

    def action_scroll_end(self) -> None:
        self.scroll_end(animate=False)


class _Dialog[T](ModalScreen[T]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "dismiss_dialog", show=False)
    ]

    def action_dismiss_dialog(self) -> None:
        self.dismiss()


class HelpDialog(_Dialog[None]):
    AUTO_FOCUS = "#help-content"

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="help-content", classes="dialog"):
            yield Static("Keyboard help", classes="title", markup=False)
            yield Static(_HELP, markup=False)
            yield Button("Close", id="close-help")

    @on(Button.Pressed, "#close-help")
    def close_help(self) -> None:
        self.dismiss()


class AgentPicker(_Dialog[str]):
    AUTO_FOCUS = "OptionList"

    def __init__(self, names: list[str], selected: str) -> None:
        super().__init__()
        self.names = names
        self.selected = selected

    def compose(self) -> ComposeResult:
        with VerticalGroup(classes="dialog"):
            yield Static("Choose an agent · Enter selects · Esc closes", markup=False)
            yield OptionList(
                *(
                    Option(display_text(name), id=str(index))
                    for index, name in enumerate(self.names)
                ),
                markup=False,
            )

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = self.names.index(self.selected)

    @on(OptionList.OptionSelected)
    def choose(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.names[event.option_index])


class ConfirmReset(_Dialog[bool]):
    AUTO_FOCUS = "#keep-chat"

    def __init__(self, question: str) -> None:
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog"):
            yield Static(display_text(self.question), markup=False)
            yield Button("Keep chat", id="keep-chat")
            yield Button("Discard chat", id="discard-chat", variant="warning")

    @on(Button.Pressed)
    def choose(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "discard-chat")


class TurnRows(VerticalGroup):
    def __init__(self, prompt: str, agent: str) -> None:
        super().__init__(classes="turn")
        self.prompt = prompt
        self.agent = agent
        self.tools = VerticalGroup(classes="tools")
        self.preview = Static("", classes="preview", markup=False)
        self._tool_rows: dict[str, Static] = {}

    def compose(self) -> ComposeResult:
        yield Static("You", classes="user title", markup=False)
        yield Static(display_text(self.prompt), markup=False)
        yield self.tools
        yield Static(display_text(self.agent), classes="assistant title", markup=False)
        yield self.preview

    def update_preview(self, projection: TurnEvents) -> None:
        for call_id, notice in projection.take_tools():
            if (row := self._tool_rows.get(call_id)) is not None:
                row.update(notice)
            else:
                row = Static(notice, classes="tool", markup=False)
                self._tool_rows[call_id] = row
                self.tools.mount(row)
        if (text := projection.take_preview()) is not None:
            self.preview.update(text)

    def complete(self, output: str) -> None:
        # Mount once, with the runtime output rather than the preview buffer.
        self.preview.remove()
        self.mount(
            Markdown(
                display_text(output), parser_factory=_markdown_parser, open_links=False
            )
        )

    def notice(self, text: str) -> None:
        self.mount(Static(display_text(text), classes="notice", markup=False))


@dataclass
class _ActiveTurn:
    request: RunRequest
    rows: TurnRows
    started: float = field(default_factory=monotonic)
    token: CancellationToken = field(default_factory=CancellationToken)
    events: TurnEvents = field(default_factory=TurnEvents)
    notices: tuple[str, ...] = ()


class VikramApp(App[None]):
    CSS_PATH = "vikram.tcss"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+q", "quit", priority=True),
        Binding("ctrl+c", "stop('ctrl+c')", priority=True, show=False),
        Binding("escape", "stop", priority=True, show=False),
        Binding("ctrl+d", "eof", priority=True, show=False),
        Binding("f1", "help", priority=True, show=False),
    ]

    def __init__(self, catalog: AgentCatalog, agent: str) -> None:
        super().__init__()
        self._catalog = catalog
        self._agent = agent
        self._history: tuple[ModelMessage, ...] = ()
        self._active: _ActiveTurn | None = None
        self._worker: Worker[TurnCompleted | Failed | TurnCancelled] | None = None
        self._exit_after_turn = False
        self._request_count: int | None = None
        self._narrow = False

    def compose(self) -> ComposeResult:
        yield Static(id="chat-header", markup=False)
        yield Transcript(id="transcript", can_focus_children=False)
        yield Composer(
            id="composer", show_cursor=False, placeholder="Type a prompt or /help"
        )
        yield Static(id="chat-footer", markup=False)

    @property
    def composer(self) -> Composer:
        return self.query_one(Composer)

    @property
    def transcript(self) -> Transcript:
        return self.query_one(Transcript)

    def on_mount(self) -> None:
        self.composer.focus()
        self._resize(self.size.width)
        self.set_interval(0.05, self._refresh_turn)

    def on_resize(self, event: events.Resize) -> None:
        self._resize(event.size.width)

    def _resize(self, width: int) -> None:
        self._narrow = width < 60
        self._refresh_header()
        self._refresh_footer()

    def _refresh_header(self) -> None:
        spec = self._catalog.specs[self._agent]
        model = "" if self._narrow else f" · {spec.model}"
        self.query_one("#chat-header", Static).update(
            display_text(f"Vikram · {self._agent}{model}")
        )

    def _refresh_footer(self) -> None:
        turn = self._active
        if turn is not None:
            state = "Stopping" if turn.token.cancelled else "Running"
            state += f" {monotonic() - turn.started:.1f}s"
            hints = (
                "Esc stop · ^Q quit"
                if self._narrow
                else "Esc/Ctrl+C stop · Ctrl+Q quit · F1 help"
            )
        else:
            state = "Idle"
            if self._request_count is not None:
                count = self._request_count
                state += f" · {count} request{'s' if count != 1 else ''}"
            hints = (
                "↵ send · F2 ↵ · F1 · ^Q"
                if self._narrow
                else "Enter send · F2 newline · F1 help · Ctrl+Q quit"
            )
        footer = self.query_one("#chat-footer", Static)
        status = f"{state}  |  {hints}"
        if footer.content != status:
            footer.update(status)
        footer.set_class(turn is not None, "active")

    def _refresh_turn(self) -> None:
        if (turn := self._active) is not None:
            with self.batch_update():
                turn.rows.update_preview(turn.events)
                self._refresh_footer()

    def _accept_event(self, turn: _ActiveTurn, event: AgentStreamEvent) -> None:
        if self._active is turn and not turn.token.cancelled:
            turn.events.accept(event)

    async def _run_turn(
        self, turn: _ActiveTurn
    ) -> TurnCompleted | Failed | TurnCancelled:
        with warnings.catch_warnings(record=True) as recorded:
            try:
                return await run_turn(
                    turn.request,
                    self._history,
                    lambda event: self._accept_event(turn, event),
                    turn.token,
                )
            finally:
                turn.notices = tuple(
                    dict.fromkeys(
                        f"{item.category.__name__}: {item.message}" for item in recorded
                    )
                )

    @on(Worker.StateChanged)
    def _worker_changed(self, event: Worker.StateChanged) -> None:
        worker, turn = self._worker, self._active
        if worker is None or event.worker is not worker or turn is None:
            return
        if event.state not in (
            WorkerState.SUCCESS,
            WorkerState.ERROR,
            WorkerState.CANCELLED,
        ):
            return
        # Treat an accepted stop as authoritative even if the run returned
        # success before Textual delivered the terminal worker state.
        stopped = turn.token.cancelled or event.state is WorkerState.CANCELLED
        with self.batch_update():
            self._apply_result(turn, worker.result, stopped, worker.error)
            self._worker = self._active = None
            self.composer.read_only = False
            self._refresh_footer()
        if self._exit_after_turn:
            self.exit()

    def _apply_result(
        self,
        turn: _ActiveTurn,
        outcome: TurnCompleted | Failed | TurnCancelled | None,
        stopped: bool,
        error: BaseException | None,
    ) -> None:
        turn.events.finish()
        turn.rows.update_preview(turn.events)
        if isinstance(outcome, TurnCompleted) and not stopped:
            turn.rows.complete(outcome.reply.output)
            self._history = outcome.history
            self._request_count = outcome.reply.model_requests
        else:
            if stopped or isinstance(outcome, TurnCancelled):
                turn.rows.notice("Interrupted · turn stopped.")
            else:
                # Unexpected exception strings can include provider payloads.
                detail = (
                    outcome.message
                    if isinstance(outcome, Failed)
                    else f"Unexpected error ({type(error).__name__})."
                )
                turn.rows.notice(f"Failed · {detail}")
            self.composer.load_text(turn.request.prompt)
            self.composer.move_cursor(self.composer.document.end)
        for notice in turn.notices:
            turn.rows.notice(f"Warning · {notice}")

    @on(Composer.Submitted)
    async def _submit(self, event: Composer.Submitted) -> None:
        if self._active is not None or isinstance(self.screen, ModalScreen):
            return
        prompt = event.prompt
        command = prompt.strip()
        if not command:
            return
        if command in {"/help", "/agent", "/new", "/exit"}:
            self.composer.load_text("")
            if command == "/help":
                self.action_help()
            elif command == "/agent":
                self.push_screen(
                    AgentPicker(list(self._catalog.agents), self._agent),
                    self._pick_agent,
                )
            elif command == "/new":
                await self._confirm_reset(
                    self._agent, "Discard this chat and start a new one?"
                )
            else:
                await self.action_quit()
            return

        request = RunRequest(version="1", agent=self._agent, prompt=prompt)
        rows = TurnRows(prompt, self._agent)
        self.composer.load_text("")
        self.composer.read_only = True
        self._request_count = None
        await self.transcript.rows.mount(rows)
        turn = self._active = _ActiveTurn(request, rows)
        self._worker = self.run_worker(self._run_turn(turn), exit_on_error=False)
        self._refresh_footer()

    async def _pick_agent(self, chosen: str | None) -> None:
        if chosen is None or chosen == self._agent:
            return
        await self._confirm_reset(chosen, f"Discard this chat and switch to {chosen}?")

    async def _confirm_reset(self, agent: str, question: str) -> None:
        async def confirm(discard: bool | None) -> None:
            if discard:
                await self._reset(agent)

        if self.transcript.rows.children:
            self.push_screen(ConfirmReset(question), confirm)
        else:
            await self._reset(agent)

    async def _reset(self, agent: str) -> None:
        await self.transcript.rows.remove_children()
        self.transcript.anchor()
        self._agent = agent
        self._history = ()
        self._request_count = None
        self._refresh_header()
        self._refresh_footer()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        modal = isinstance(self.screen, ModalScreen)
        if action == "stop":
            return self._active is not None and (not modal or parameters == ("ctrl+c",))
        if action == "eof":
            return not modal and self._active is None and not self.composer.text
        if action == "help":
            return not modal
        return super().check_action(action, parameters)

    def action_help(self) -> None:
        self.push_screen(HelpDialog())

    def action_eof(self) -> None:
        self.exit()

    def action_stop(self, _key: str = "escape") -> None:
        if self._active is not None:
            self._active.token.cancel()
            self._refresh_footer()

    async def action_quit(self) -> None:
        if self._active is None:
            self.exit()
        else:
            self._exit_after_turn = True
            self.action_stop()
