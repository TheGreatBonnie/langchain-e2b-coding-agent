from textual.widgets import RichLog
from rich.text import Text
from console.events import DiffProduced


class DiffPane(RichLog):
    def add_diff(self, e: DiffProduced) -> None:
        self.write(Text(f"{e.path}  +{e.added} -{e.removed}", style="bold cyan"))
        for line in e.unified_diff.splitlines()[:400]:
            style = "green" if line.startswith("+") else "red" if line.startswith("-") else "dim"
            self.write(Text(line, style=style))
        self.write("")
