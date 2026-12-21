from console.commands import parse
from console.events import AgentStatus


def test_free_text_is_task_when_idle():
    c = parse("write tests", AgentStatus.IDLE)
    assert c.kind == "task" and c.arg == "write tests"


def test_free_text_is_steer_when_running():
    c = parse("use pytest", AgentStatus.RUNNING)
    assert c.kind == "steer" and c.arg == "use pytest"


def test_slash_commands_parse():
    assert parse("/cancel", AgentStatus.RUNNING).kind == "cancel"
    assert parse("/demo", AgentStatus.IDLE).kind == "demo"
    assert parse("/diff app/main.py", AgentStatus.IDLE).arg == "app/main.py"
    assert parse("/help", AgentStatus.IDLE).kind == "help"
    assert parse("  ", AgentStatus.IDLE).kind == "noop"


from console.commands import Command


def test_model_commands_parse():
    assert parse("/models", AgentStatus.IDLE) == Command("models", "")
    assert parse("/models deepseek-flash", AgentStatus.IDLE) == Command("models", "deepseek-flash")
    assert parse("/model", AgentStatus.IDLE) == Command("help", "/model")
    assert parse("/models", AgentStatus.RUNNING) == Command("models", "")
