import pytest

from console.__main__ import _local_backend


@pytest.mark.asyncio
async def test_local_backend_writes_to_host_root(tmp_path):
    backend = _local_backend(tmp_path)
    result = await backend.awrite("hello.py", "print('hi')\n")
    assert getattr(result, "error", None) is None
    assert (tmp_path / "hello.py").read_text() == "print('hi')\n"
    out = await backend.aexecute("python3 hello.py")
    assert "hi" in (getattr(out, "output", "") or "")
