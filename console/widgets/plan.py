from textual.widgets import Tree
from console.render import TODO_STATUS_ICONS


class PlanPane(Tree):
    def __init__(self, label: str = "Plan", *args, **kwargs) -> None:
        # Textual 8.2.8 Tree requires a label; brief/test construct PlanPane() with none.
        super().__init__(label, *args, **kwargs)

    def on_mount(self) -> None:
        self.root.expand()

    def render_todos(self, todos: list[dict]) -> None:
        self.clear()
        for todo in todos:
            status = str(todo.get("status", "pending"))
            self.root.add_leaf(f"{TODO_STATUS_ICONS.get(status, '•')} {todo.get('content', '')}")
        self.root.expand()
