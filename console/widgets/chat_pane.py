from textual.widgets import RichLog
from rich.markdown import Markdown
from rich.text import Text
from console.events import AgentEvent, Message
from console.widgets.welcome import welcome_text


class ChatPane(RichLog):
    def show_welcome(self, data: dict) -> None:
        self.clear()
        if "checks" in data:
            self.write(welcome_text(data["checks"], data.get("examples", [])))
            return
        self.write(Markdown("# 👋 Welcome\n\nConnect a sandbox, then describe a task below."))
        for task in data.get("examples", []):
            self.write(f" • {task}")

    def add_event(self, event: AgentEvent) -> None:
        if isinstance(event, Message):
            self.write(Markdown(event.text))

    def write_catalog(self, lines: list[str]) -> None:
        self.write(Text("Available models", style="bold cyan"))
        for line in lines:
            self.write(Text(line))
        self.write("")
