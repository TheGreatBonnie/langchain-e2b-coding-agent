from textual.widgets import Tree
from rich.text import Text

from console.render import TODO_STATUS_COLORS, TODO_STATUS_ICONS


def todo_label(todo: dict) -> Text:
    """One styled plan line: status-colored icon+content, dim status word."""
    status = str(todo.get("status", "pending"))
    color = TODO_STATUS_COLORS.get(status, "white")
    icon = TODO_STATUS_ICONS.get(status, "•")
    label = Text()
    label.append(f"{icon} {todo.get('content', '')}", style=color)
    label.append(f" [{status}]", style="dim")
    return label


class PlanPane(Tree):
    def __init__(self, label: str = "Plan", *args, **kwargs) -> None:
        # Textual 8.2.8 Tree requires a label; brief/test construct PlanPane() with none.
        super().__init__(label, *args, **kwargs)

    def on_mount(self) -> None:
        self.root.expand()

    def render_todos(self, todos: list[dict]) -> None:
        self.clear()
        for todo in todos:
            self.root.add_leaf(todo_label(todo))
        self.root.expand()
