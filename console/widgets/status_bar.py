from textual.widgets import Static
from console.events import AgentStatus

_DOT = {AgentStatus.IDLE: "●", AgentStatus.RUNNING: "◐", AgentStatus.AWAITING_APPROVAL: "◆",
        AgentStatus.CANCELLING: "◌", AgentStatus.FINISHED: "✓", AgentStatus.ERROR: "✗"}


class StatusBar(Static):
    def update_status(self, status: AgentStatus, model: str, sandbox_id, done: int, total: int,
                      elapsed_s: float | None = None, error_count: int = 0,
                      session_tokens: int = 0) -> None:
        from console.render import fmt_tokens

        sandbox = sandbox_id or "not connected"
        elapsed = f"   {elapsed_s:.0f}s" if elapsed_s is not None else ""
        errors = f"   errors: {error_count}" if error_count else ""
        tokens = f"   {fmt_tokens(session_tokens)} tok" if session_tokens else ""
        self.update(f"{_DOT.get(status,'')} {status.value}   model: {model}   sandbox: {sandbox}   plan: {done}/{total}{elapsed}{errors}{tokens}")
