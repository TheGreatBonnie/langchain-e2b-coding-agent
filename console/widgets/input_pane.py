from textual.widgets import Input


class InputPane(Input):
    def __init__(self):
        super().__init__(placeholder="Describe a task or type /help", id="input")
