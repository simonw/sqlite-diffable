from click.testing import CliRunner
from contextlib import closing
from sqlite_diffable import cli
import sqlite3
import sqlite_utils
import json
import hashlib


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
    with closing(sqlite3.connect(one_table_db)) as conn:
        (schema,) = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("one_table",),
        ).fetchone()
    assert {
        "name": "one_table",
        "columns": ["id", "name"],
        "schema": schema,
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


def test_dump_escaped_names(tmp_path):
    db_path = str(tmp_path / "original.db")
    db = sqlite_utils.Database(db_path)
    stems = {
        "foo/bar": "foo%2Fbar",
        "foobar": "foobar",
        "foo%2Fbar": "foo%252Fbar",
        "foo\\bar": "foo%5Cbar",
    }
    for value, name in enumerate(stems):
        db[name].insert({"value": value})

    runner = CliRunner()
    output_dir = tmp_path / "out"
    result = runner.invoke(cli.cli, ["dump", db_path, str(output_dir), "--all"])
    assert result.exit_code == 0, result.output
    assert {path.name for path in output_dir.iterdir()} == {
        stem + suffix
        for stem in stems.values()
        for suffix in (".ndjson", ".metadata.json")
    }

    single_dir = tmp_path / "single"
    result = runner.invoke(cli.cli, ["dump", db_path, str(single_dir), "foo/bar"])
    assert result.exit_code == 0, result.output
    assert {path.name for path in single_dir.iterdir()} == {
        "foo%2Fbar.ndjson",
        "foo%2Fbar.metadata.json",
    }
    for path in single_dir.iterdir():
        assert path.read_bytes() == (output_dir / path.name).read_bytes()

    restore_path = str(tmp_path / "restored.db")
    result = runner.invoke(cli.cli, ["load", restore_path, str(output_dir)])
    assert result.exit_code == 0, result.output
    restored = sqlite_utils.Database(restore_path)
    for value, name in enumerate(stems):
        assert list(restored[name].rows) == [{"value": value}]

    result = runner.invoke(cli.cli, ["objects", str(output_dir / "foo%2Fbar.ndjson")])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"value": 0}


def test_dump_long_names(tmp_path):
    db_path = str(tmp_path / "original.db")
    db = sqlite_utils.Database(db_path)
    unicode_name = "\u96ea" * 65 + " lot"
    expanded_name = "\u96ea" * 73 + "%" * 18
    fallback_stem = "%00" + hashlib.sha256(expanded_name.encode("utf-8")).hexdigest()
    names = (unicode_name, expanded_name, fallback_stem)
    for value, name in enumerate(names):
        db[name].insert({"value": value})

    runner = CliRunner()
    output_dir = tmp_path / "out"
    result = runner.invoke(cli.cli, ["dump", db_path, str(output_dir), "--all"])
    assert result.exit_code == 0, result.output
    assert (output_dir / (unicode_name + ".ndjson")).exists()
    assert (output_dir / (fallback_stem + ".ndjson")).exists()
    assert (output_dir / ("%25" + fallback_stem[1:] + ".ndjson")).exists()

    restore_path = str(tmp_path / "restored.db")
    result = runner.invoke(cli.cli, ["load", restore_path, str(output_dir)])
    assert result.exit_code == 0, result.output
    restored = sqlite_utils.Database(restore_path)
    for value, name in enumerate(names):
        assert list(restored[name].rows) == [{"value": value}]


def test_load_name_containing_metadata(tmp_path):
    db_path = str(tmp_path / "original.db")
    db = sqlite_utils.Database(db_path)
    db["record.metadata"].insert({"value": 42})

    runner = CliRunner()
    output_dir = tmp_path / "out"
    result = runner.invoke(cli.cli, ["dump", db_path, str(output_dir), "--all"])
    assert result.exit_code == 0, result.output
    assert (output_dir / "record.metadata.ndjson").exists()

    restore_path = str(tmp_path / "restored.db")
    result = runner.invoke(cli.cli, ["load", restore_path, str(output_dir)])
    assert result.exit_code == 0, result.output
    restored = sqlite_utils.Database(restore_path)
    assert list(restored["record.metadata"].rows) == [{"value": 42}]


def test_load_legacy_filenames(tmp_path):
    (tmp_path / "foobar.metadata.json").write_text(
        json.dumps(
            {
                "name": "foo/bar",
                "columns": ["value"],
                "schema": 'CREATE TABLE "foo/bar" (value INTEGER)',
            }
        )
    )
    (tmp_path / "foobar.ndjson").write_text("[42]\n")

    restore_path = str(tmp_path / "restored.db")
    result = CliRunner().invoke(cli.cli, ["load", restore_path, str(tmp_path)])
    assert result.exit_code == 0, result.output
    restored = sqlite_utils.Database(restore_path)
    assert list(restored["foo/bar"].rows) == [{"value": 42}]
