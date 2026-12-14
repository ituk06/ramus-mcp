"""Local Ramus MCP for single-branch RSF projects."""

import os
import tempfile
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

from defusedxml.ElementTree import fromstring
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .tools_extra import install

mcp = FastMCP("ramus")
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
TEXT = "data/Core/attribute_texts.xml"


def directory():
    root = Path(
        os.environ.get("RAMUS_DIR", str(Path.home() / "Documents" / "RamusModels"))
    ).expanduser()
    if "RAMUS_DIR" not in os.environ:
        root.mkdir(exist_ok=True, parents=True)
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("RAMUS_DIR must reference a directory")
    return root


def project(name):
    if Path(name).name != name or Path(name).suffix.lower() != ".rsf":
        raise ValueError("Expected a single .rsf filename")
    path = directory() / name
    if path.is_symlink():
        raise ValueError("Symlinks are unsupported")
    return path


def rows(table):
    fields = {f.get("id"): f.get("name") for f in table.find("fields")}
    for row in table.find("data"):
        cells = {fields[f.get("id")]: f for f in row}
        values = {k: f.text or "" for k, f in cells.items()}
        if values.get("VALUE_BRANCH_ID", "0") != "0":
            raise ValueError("Only single-branch models are supported")
        yield values, cells


def parse(z):
    if (
        len(set(z.namelist())) != len(z.namelist())
        or sum(entry.file_size for entry in z.infolist()) > 64 * 1024**2
    ):
        raise ValueError("Duplicate entries or project larger than 64 MiB uncompressed")

    def table(key):
        tree = fromstring(z.read("data/" + key + ".xml"), forbid_dtd=True)
        return [r for r, _ in rows(tree)]

    if table("branches"):
        raise ValueError("Branch history is unsupported")
    qualifiers = {q["QUALIFIER_ID"]: q for q in table("qualifiers")}
    elements = {
        r["ELEMENT_ID"]: qualifiers[r["QUALIFIER_ID"]]
        for r in table("elements")
        if r["REMOVED_BRANCH_ID"] == "2147483647"
    }
    hierarchy = {r["ELEMENT_ID"]: r for r in table("Core/attribute_hierarchicals")}
    rects = {r["ELEMENT_ID"]: r for r in table("IDEF0/attribute_rectangles")}
    tree = fromstring(z.read(TEXT), forbid_dtd=True)
    names = {}
    for r, cells in rows(tree):
        key = r["ELEMENT_ID"]
        if key in elements and r["ATTRIBUTE_ID"] == elements[key]["ATTRIBUTE_FOR_NAME"]:
            if key in names:
                raise ValueError("Ambiguous name")
            names[key] = cells.get("VALUE")

    def label(key):
        return (names[key].text or "") if names.get(key) is not None else ""

    types = {
        r["ELEMENT_ID"]: int(r["TYPE"]) for r in table("IDEF0/attribute_function_types")
    }
    modes = {
        r["ELEMENT_ID"]: int(r["TYPE"])
        for r in table("IDEF0/attribute_decomposition_types")
    }
    blocks = []
    for key in rects:
        if key not in elements:
            continue
        h = hierarchy[key]
        rect = rects.get(key, {})
        blocks.append(
            dict(
                id=int(key),
                name=label(key),
                kind={1001: "entity", 1002: "store", 1003: "role"}.get(
                    types.get(key), "process"
                ),
                notation={1: "DFD", 2: "DFDS"}.get(
                    modes.get(h["PARENT_ELEMENT_ID"]), "IDEF0"
                ),
                model=elements[key]["QUALIFIER_NAME"],
                parent_id=int(h["PARENT_ELEMENT_ID"]),
                previous_id=int(h["PREVIOUS_ELEMENT_ID"]),
                bounds={
                    k.lower(): float(rect[k])
                    for k in ("X", "Y", "WIDTH", "HEIGHT")
                    if k in rect
                },
            )
        )
    streams = [
        dict(id=int(k), name=label(k))
        for k, q in elements.items()
        if q["QUALIFIER_NAME"] == "F_STREAMS"
    ]
    return dict(blocks=blocks, streams=streams), tree, names


@mcp.tool(annotations=READ)
def list_projects() -> list[str]:
    """List RSF files in the configured directory."""
    return sorted(
        p.name
        for p in directory().iterdir()
        if p.suffix.lower() == ".rsf" and not p.is_symlink() and p.is_file()
    )


@mcp.tool(annotations=READ)
def read_model(filename: str) -> dict[str, object]:
    """Read blocks, hierarchy, geometry and stream names. Stream endpoints are not resolved."""
    with ZipFile(project(filename)) as archive:
        return parse(archive)[0]


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        openWorldHint=False,
        idempotentHint=False,
    )
)
def rename_block_copy(
    filename: str, block_id: int, new_name: str, output: str
) -> dict[str, object]:
    """Rename an existing named block in a NEW .rsf file. Never overwrite files."""
    rename_labels_copy(filename, {str(block_id): new_name}, output, blocks_only=True)
    return dict(filename=output, block_id=block_id, name=new_name)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        openWorldHint=False,
        idempotentHint=False,
    )
)
def rename_labels_copy(
    filename: str, changes: dict[str, str], output: str, blocks_only: bool = False
) -> dict[str, object]:
    """Rename named blocks and streams by numeric element ID in a new copy. A stream name applies to every linked sector."""
    target = project(output)
    if not changes or any(not v.strip() or len(v) > 1024 for v in changes.values()):
        raise ValueError("Provide nonblank names up to 1024 characters")
    with (
        ZipFile(project(filename)) as source,
        tempfile.TemporaryDirectory(dir=target.parent) as tmp,
    ):
        model, tree, names = parse(source)
        items = {
            str(o["id"]): o
            for o in model["blocks"] + ([] if blocks_only else model["streams"])
        }
        for key, new_name in changes.items():
            if key not in items or names.get(key) is None:
                raise ValueError(
                    "Expected a block or stream with an existing text attribute"
                )
            names[key].text = new_name
            items[key]["name"] = new_name
        copy = Path(tmp) / "copy.rsf"
        with ZipFile(copy, "w", compression=ZIP_DEFLATED) as dest:
            for entry in source.namelist():
                data = (
                    ElementTree.tostring(tree, encoding="utf-8", xml_declaration=True)
                    if entry == TEXT
                    else source.read(entry)
                )
                dest.writestr(entry, data)
        with ZipFile(copy) as check:
            if check.testzip() or parse(check)[0] != model:
                raise ValueError("Copy verification failed")
        os.link(copy, target)
    return dict(filename=output, changed=len(changes))


install(mcp, project, directory, parse, READ, rows)


def main():
    import argparse

    from . import __version__

    parser = argparse.ArgumentParser(description="Ramus MCP stdio server")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--dir", help="Existing project directory")
    args = parser.parse_args()
    if args.dir:
        os.environ["RAMUS_DIR"] = args.dir
    directory()
    mcp.run(transport="stdio")
