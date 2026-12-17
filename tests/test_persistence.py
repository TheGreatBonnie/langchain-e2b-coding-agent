# tests/test_persistence.py
import pytest


@pytest.mark.asyncio
async def test_runner_counts_tokens_from_complete_messages_only():
    from langchain_core.messages import AIMessage, AIMessageChunk

    from console.events import AgentFinished
    from console.runner import RealRunner

    class FakeBackend:
        async def aread(self, *a, **k): ...

    class FakeGraph:
        async def astream(self, _input, **kwargs):
            yield {"type": "messages", "ns": [], "data": (
                AIMessageChunk(content="Hel", id="m1",
                               usage_metadata={"input_tokens": 999, "output_tokens": 999,
                                               "total_tokens": 1998}), {})}
            yield {"type": "values", "ns": [], "data": {"messages": [
                AIMessage(content="Hello", id="m1",
                          usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})]}}

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(), build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    events = [e async for e in runner.stream()]
    finished = events[-1]
    assert isinstance(finished, AgentFinished)
    assert (finished.input_tokens, finished.output_tokens) == (10, 5)  # chunk usage ignored


@pytest.mark.asyncio
async def test_steer_reuses_runner_via_continue_with():
    from console.controller import AgentController
    from console.events import AgentFinished, AgentStarted

    builds = []

    class Runner:
        def __init__(self): self.continued = []; self.cancelled = False
        async def stream(self):
            yield AgentStarted("s", "t", "m"); yield AgentFinished("done")
        async def continue_with(self, task):
            self.continued.append(task)
            yield AgentStarted("s", task, "m"); yield AgentFinished("done")
        async def resume(self, decision):
            if False: yield
        async def cancel(self): self.cancelled = True

    runner = Runner()
    def factory(task):
        builds.append(task)
        return runner

    ctrl = AgentController(factory)
    _ = [e async for e in ctrl.start("first")]
    _ = [e async for e in ctrl.steer("change direction")]
    assert builds == ["first"]            # no rebuild on steer
    assert runner.cancelled is True
    assert len(runner.continued) == 1 and "change direction" in runner.continued[0]
