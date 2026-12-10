from textual.widgets import Static
from console.events import AgentStatus

_DOT = {AgentStatus.IDLE: "●", AgentStatus.RUNNING: "◐", AgentStatus.AWAITING_APPROVAL: "◆",
        AgentStatus.CANCELLING: "◌", AgentStatus.FINISHED: "✓", AgentStatus.ERROR: "✗"}


class StatusBar(Static):
    def update_status(self, status: AgentStatus, model: str, sandbox_id, done: int, total: int) -> None:
        sandbox = sandbox_id or "not connected"
        self.update(f"{_DOT.get(status,'')} {status.value}   model: {model}   sandbox: {sandbox}   plan: {done}/{total}")
