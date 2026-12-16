"""Integration test using a private temporary copy of a local RSF."""

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def test(source, folder):
    name = source.name
    original = folder / name
    shutil.copyfile(source, original)
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(Path(__file__).with_name("server.py").resolve())],
        env={"RAMUS_DIR": str(folder)},
    )
    async with stdio_client(params) as pipes, ClientSession(*pipes) as client:
        await client.initialize()
        tools = await client.list_tools()
        assert {t.name for t in tools.tools} == {
            "list_projects",
            "open_project",
            "export_diagram",
            "edit_model_copy",
            "read_model",
            "rename_block_copy",
            "rename_labels_copy",
            "analyze_image",
            "create_model",
            "preview_diagram",
            "read_connections",
            "validate_diagram",
            "attach_page",
            "decompose_process",
        }
        assert (await client.call_tool("list_projects")).structuredContent[
            "result"
        ] == [name]

        async def read(filename):
            res = await client.call_tool("read_model", {"filename": filename})
            assert not res.isError, res.content
            return res.structuredContent

        model = await read(name)
        blocks = model["blocks"]
        print(name, len(blocks), "blocks,", len(model["streams"]), "streams")
        block = next(b for b in blocks if b["name"])
        args = dict(
            filename=name,
            output="new.rsf",
            block_id=block["id"],
            new_name="Проверка <тест> & связь",
        )
        result = await client.call_tool("rename_block_copy", args)
        assert not result.isError, result.content
        block["name"] = args["new_name"]
        assert await read("new.rsf") == model
        assert (await client.call_tool("rename_block_copy", args)).isError
        assert (
            await client.call_tool("read_model", {"filename": "../" + name})
        ).isError
        assert source.read_bytes() == original.read_bytes()
        with ZipFile(original) as a, ZipFile(folder / "new.rsf") as b:
            assert a.namelist() == b.namelist()
            assert [k for k in a.namelist() if a.read(k) != b.read(k)] == [
                "data/Core/attribute_texts.xml"
            ]


if __name__ == "__main__":
    files = list(Path(os.environ["RAMUS_DIR"]).glob("*.rsf"))
    assert files, "Provide at least one RSF with a named block"
    for source in files:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(test(source, Path(tmp)))
