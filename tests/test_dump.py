from click.testing import CliRunner
from sqlite_diffable import cli
import sqlite_utils
import json
import sqlite3
import pytest


def test_dump(one_table_db, tmpdir):
    output_dir = tmpdir / "out"
    result = CliRunner().invoke(
        cli.cli, ["dump", one_table_db, str(output_dir), "one_table"]
    )
    assert result.exit_code == 0, result.output
    # out/ should now have a single file in it
    ndjson = output_dir / "one_table.ndjson"
    metadata = output_dir / "one_table.metadata.json"
    assert ndjson.exists()
    assert metadata.exists()
    assert [[1, "Stacey"], [2, "Tilda"], [3, "Bartek"]] == [
        json.loads(line) for line in ndjson.open()
    ]
    assert {
        "name": "one_table",
        "columns": ["id", "name"],
        "schema": "CREATE TABLE [one_table] (\n   [id] INTEGER PRIMARY KEY,\n   [name] TEXT\n)",
    } == json.load(metadata)


def test_dump_all(two_tables_db, tmpdir):
    output_dir = tmpdir / "out"
    result = CliRunner().invoke(
        cli.cli, ["dump", two_tables_db, str(output_dir), "--all"]
    )
    assert result.exit_code == 0, result.output
    assert (output_dir / "one_table.ndjson").exists()
    assert (output_dir / "one_table.metadata.json").exists()
    assert (output_dir / "second_table.ndjson").exists()
    assert (output_dir / "second_table.metadata.json").exists()


def test_dump_exclude(two_tables_db, tmpdir):
    output_dir = tmpdir / "out"
    result = CliRunner().invoke(
        cli.cli, ["dump", two_tables_db, str(output_dir), "--all", "--exclude", "second_table"]
    )
    assert result.exit_code == 0, result.output
    assert (output_dir / "one_table.ndjson").exists()
    assert (output_dir / "one_table.metadata.json").exists()
    assert not (output_dir / "second_table.ndjson").exists()
    assert not (output_dir / "second_table.metadata.json").exists()


def test_load(two_tables_db, tmpdir):
    output_dir = tmpdir / "out"
    restore_db = tmpdir / "restore.db"
    result = CliRunner().invoke(
        cli.cli, ["dump", str(two_tables_db), str(output_dir), "--all"]
    )
    assert result.exit_code == 0, result.output
    # Now load it again
    result2 = CliRunner().invoke(cli.cli, ["load", str(restore_db), str(output_dir)])
    assert result2.exit_code == 0, result2.output
    db = sqlite_utils.Database(str(restore_db))
    assert set(db.table_names()) == {"second_table", "one_table"}
    assert list(db["one_table"].rows) == [
        {"id": 1, "name": "Stacey"},
        {"id": 2, "name": "Tilda"},
        {"id": 3, "name": "Bartek"},
    ]
    assert list(db["second_table"].rows) == [
        {"id": 1, "name": "Cleo"},
    ]
    # Running load a second time should error
    result3 = CliRunner().invoke(cli.cli, ["load", str(restore_db), str(output_dir)])
    assert result3.exit_code == 1
    assert (
        "already exists\n\nUse the --replace option to over-write existing tables\n"
    ) in result3.output
    # Using --replace should work correctly
    (output_dir / "one_table.ndjson").write_text(
        '[1, "Stacey"]\n[2, "Tilda"]\n', "utf-8"
    )
    result4 = CliRunner().invoke(
        cli.cli, ["load", str(restore_db), str(output_dir), "--replace"]
    )
    assert result4.exit_code == 0
    assert list(db["one_table"].rows) == [
        {"id": 1, "name": "Stacey"},
        {"id": 2, "name": "Tilda"},
    ]


@pytest.mark.skipif(
    sqlite3.sqlite_version_info < (3, 31, 0), reason="Needs generated columns"
)
@pytest.mark.parametrize("storage", ("VIRTUAL", "STORED"))
@pytest.mark.parametrize("position", ("first", "middle", "last"))
def test_generated_columns(storage, position, tmpdir):
    dbpath = str(tmpdir / "generated.db")
    generated = "label TEXT GENERATED ALWAYS AS (name || '!') " + storage
    columns = ["id INTEGER PRIMARY KEY", "name TEXT", "note TEXT"]
    columns.insert({"first": 0, "middle": 1, "last": len(columns)}[position], generated)
    with sqlite3.connect(dbpath) as db:
        db.execute("CREATE TABLE generated (" + ", ".join(columns) + ")")
        db.executemany(
            "INSERT INTO generated (id, name, note) VALUES (?, ?, ?)",
            [(1, "Ada", None), (2, "Grace", "note")],
        )
        schema = db.execute(
            "SELECT sql FROM sqlite_master WHERE name = ?", ("generated",)
        ).fetchone()[0]
    output = tmpdir / "out"
    runner = CliRunner()
    dumped = runner.invoke(cli.cli, ["dump", dbpath, str(output), "generated"])
    assert dumped.exit_code == 0, dumped.output
    metadata = json.loads((output / "generated.metadata.json").read_text("utf-8"))
    assert metadata["columns"] == ["id", "name", "note"]
    assert metadata["schema"] == schema
    assert [json.loads(line) for line in (output / "generated.ndjson").open()] == [
        [1, "Ada", None],
        [2, "Grace", "note"],
    ]
    objects = runner.invoke(
        cli.cli, ["objects", str(output / "generated.ndjson"), "--array"]
    )
    assert objects.exit_code == 0, objects.output
    assert json.loads(objects.output) == [
        {"id": 1, "name": "Ada", "note": None},
        {"id": 2, "name": "Grace", "note": "note"},
    ]
    restored = str(tmpdir / "restored.db")
    loaded = runner.invoke(cli.cli, ["load", restored, str(output)])
    assert loaded.exit_code == 0, loaded.output
    with sqlite3.connect(restored) as db:
        assert db.execute(
            "SELECT id, name, note, label FROM generated ORDER BY id"
        ).fetchall() == [
            (1, "Ada", None, "Ada!"),
            (2, "Grace", "note", "Grace!"),
        ]
        db.execute("UPDATE generated SET name = 'New' WHERE id = 1")
        assert db.execute("SELECT label FROM generated WHERE id = 1").fetchone() == (
            "New!",
        )
