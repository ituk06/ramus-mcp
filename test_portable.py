"""Exercise the installed wheel over stdio on all supported operating systems."""

import asyncio
import faulthandler
import json
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image, ImageDraw


async def run(folder):
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-I",
            "-u",
            "-c",
            "import faulthandler; faulthandler.dump_traceback_later(50); from ramus_mcp.server import main; main()",
            "--dir",
            str(folder),
        ],
    )
    async with stdio_client(params) as pipes, ClientSession(*pipes) as c:
        print("initializing", flush=True)
        await c.initialize()
        assert len((await c.list_tools()).tools) == 14
        assert (await c.list_prompts()).prompts[0].name == "transfer_diagram"

        async def call(tool, fail=False, **args):
            print(tool, flush=True)
            res = await c.call_tool(tool, args)
            assert bool(res.isError) == fail, (
                res.content[0].text if res.isError else tool
            )
            return res

        for file in ("example", "dfd"):
            model = json.loads(Path(file + ".json").read_text(encoding="utf-8"))
            name = file + ".rsf"
            await call("create_model", diagram=model, output=name)
            original = (folder / name).read_bytes()
            export = (await call("export_diagram", filename=name)).structuredContent
            assert len(export["sector_ids"]) == len(model["arrows"])
            key = export["diagram"]["blocks"][0]["id"]
            await call(
                "edit_model_copy",
                filename=name,
                output="edit" + name,
                upsert_blocks=[dict(id=key, name="Новый блок")],
            )
            edited = (
                await call("export_diagram", filename="edit" + name)
            ).structuredContent
            assert edited["diagram"]["blocks"][0]["name"] == "Новый блок"
            assert edited["diagram"]["arrows"] == export["diagram"]["arrows"]
            await call(
                "edit_model_copy",
                True,
                filename=name,
                output="invalid.rsf",
                delete_blocks=[key],
            )
            assert not (folder / "invalid.rsf").exists()
            assert (folder / name).read_bytes() == original
            await call("create_model", True, diagram=model, output=name)
            await call("create_model", True, diagram=model, output="../bad.rsf")
            data = (await call("read_model", filename=name)).structuredContent
            assert [b["name"] for b in data["blocks"]] == [
                b["name"] for b in model["blocks"]
            ]
            assert data["blocks"][0]["notation"] == model.get("notation", "IDEF0")
            assert (await call("preview_diagram", diagram=model)).content[
                0
            ].type == "image"
            assert len(
                (
                    await call("read_connections", filename=name, page_id=3)
                ).structuredContent["sectors"]
            ) == (2 if file == "dfd" else 4)
            await call(
                "rename_labels_copy",
                filename=name,
                output="copy" + name,
                changes={str(data["streams"][0]["id"]): "Новый поток"},
            )
            assert (await call("read_model", filename="copy" + name)).structuredContent[
                "streams"
            ][0]["name"] == "Новый поток"
        await call(
            "edit_model_copy",
            filename=name,
            output="modified.rsf",
            delete_blocks=[key],
            delete_sectors=[export["sector_ids"][0]],
            upsert_blocks=[dict(id="external", name="Партнёр", kind="entity")],
            add_arrows=[
                dict(
                    source="external",
                    target=export["diagram"]["blocks"][1]["id"],
                    name="Запрос",
                )
            ],
        )
        copy = (
            await call("export_diagram", filename="modified.rsf")
        ).structuredContent["diagram"]
        assert {e["name"] for e in copy["arrows"]} == {"Запись", "Запрос"}
        assert {b["name"] for b in copy["blocks"]} == {
            "Партнёр",
            "Журнал",
            "Зарегистрировать обращение",
        }
        await call("open_project", True, filename="../missing.rsf")
        pic = Image.new("RGB", (800, 444), "white")
        ImageDraw.Draw(pic).rectangle((220, 140, 590, 260), outline="black", width=2)
        pic.save(folder / "test.png")
        result = await call("analyze_image", filename="test.png", local_ocr=False)
        assert result.content[1].type == "image"
        assert json.loads(result.content[0].text)["draft"]["blocks"]
        print("Portable MCP tests passed", sys.platform)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        faulthandler.dump_traceback_later(90, exit=True)
        asyncio.run(run(Path(tmp)))
        faulthandler.cancel_dump_traceback_later()
