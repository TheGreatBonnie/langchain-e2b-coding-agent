from textual.widgets import RichLog
from rich.markdown import Markdown
from console.events import AgentEvent, Message


class ChatPane(RichLog):
    def show_welcome(self, data: dict) -> None:
        self.clear()
        self.write(Markdown("# 👋 Welcome\n\nConnect a sandbox, then describe a task below."))
        for task in data.get("examples", []):
            self.write(f" • {task}")

    def add_event(self, event: AgentEvent) -> None:
        if isinstance(event, Message):
            self.write(Markdown(event.text))
