"""Snapshot read-and-transform planner tests (coding review console, step B3).

Covers the pure planner that reads each coder's personal library, maps coder
dimensions onto the owner's field definitions, converts stored text into the
canonical consensus shapes, and reports skipped and cleared cells. The tests
drive the real product paths only: dimensions are created and edited through
``coscreen.coding``, coder stores receive owner field identities through the
real scheme export/import, correspondences come from
``coscreen.coding_evidence.mapping``, the earlier snapshot row is written
through ``coscreen.coding_consensus.append_rater_record``.

Required coverage:

  1. conversion of the four field dtypes, byte-exact canonical shapes
  2. source is exactly the two fixed keys, no time or actor names
  3. coder-side definition drift -> cell skipped with ``definition_changed``
  4. cell emptied by the coder after a snapshot -> reported in ``cleared``
  5. never-filled cells appear neither in rows nor in cleared
  6. value invalid against the owner definition -> skipped and reported
  7. same input -> identical output; the planner writes nothing
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_fixture = tempfile.TemporaryDirectory(prefix="rf_snapshot_read_")
os.environ.setdefault("COBOOKSHELF_DATA_DIR", _fixture.name)
os.environ.setdefault("REVIEWFLOW_MODE", "server")

from coscreen import coding, coding_consensus, coding_evidence, db as articles_db
from coscreen.models import Article

ITEM_KEYS = ("K1", "K2")
OWNER, CODER_ONE, CODER_TWO = "11", "12", "13"


def _fresh_db(root: Path, name: str) -> Path:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "screener.db"


def _seed_articles(db: Path) -> None:
    articles_db.init_db(db)
    articles_db.upsert_articles(
        db, [Article(zotero_key=key, title=f"T{key}") for key in ITEM_KEYS], [])


def _seed_owner_scheme(db: Path) -> dict[str, int]:
    dims = {
        "group": coding.add_dimension(db, "分组", "choice", ["试验组", "对照组"]),
        "tags": coding.add_dimension(db, "标签", "choice", ["a", "b", "c"], multi_select=True),
        "sample": coding.add_dimension(db, "样本量", "numeric", [], unit="人"),
        "note": coding.add_dimension(db, "备注", "text", []),
    }
    coding_evidence.ensure_fields(db)
    by_name = {row["name"]: str(row.get("field_id") or row["id"])
               for row in coding_evidence.field_rows(db)}
    field_keys = {"group": by_name["分组"], "tags": by_name["标签"],
                  "sample": by_name["样本量"], "note": by_name["备注"]}
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE workflow_state SET evidence_json=? WHERE singleton=1",
            (json.dumps(sorted(field_keys.values())),))
    dims["field_keys"] = field_keys
    return dims


class SnapshotPlannerTests(unittest.TestCase):
    """One shared fixture scenario asserted from several angles."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_snapshot_case_")
        root = Path(cls._tmp.name)
        cls.owner_db = _fresh_db(root, "owner")
        cls.coder_one_db = _fresh_db(root, "coder-one")
        cls.coder_two_db = _fresh_db(root, "coder-two")
        cls.consensus_db = root / "collab" / "collab.db"
        cls.consensus_db.parent.mkdir(parents=True, exist_ok=True)
        for db in (cls.owner_db, cls.coder_one_db, cls.coder_two_db):
            _seed_articles(db)
        cls.dims = _seed_owner_scheme(cls.owner_db)
        cls.keys = cls.dims["field_keys"]

        # Coder stores receive the owner's stable field identities through the
        # real scheme round-trip, exactly as sharing a coding plan does.
        scheme = coding.export_scheme(cls.owner_db)
        coding.import_scheme(cls.coder_one_db, json.loads(json.dumps(scheme)))
        coding.import_scheme(cls.coder_two_db, json.loads(json.dumps(scheme)))
        cls.mapping_one, cls.issues_one, _ = coding_evidence.mapping(
            cls.coder_one_db, cls.owner_db)
        cls.mapping_two, cls.issues_two, _ = coding_evidence.mapping(
            cls.coder_two_db, cls.owner_db)

        def dim_for(mapping: dict[int, str], name: str) -> int:
            field_key = cls.keys[name]
            return next(dim for dim, key in mapping.items() if key == field_key)

        # Coder one fills every dtype; the note on K2 is cleared after an
        # earlier snapshot wrote it into the consensus store.
        one = {"group": dim_for(cls.mapping_one, "group"),
               "tags": dim_for(cls.mapping_one, "tags"),
               "sample": dim_for(cls.mapping_one, "sample"),
               "note": dim_for(cls.mapping_one, "note")}
        coding.save_coding_value(cls.coder_one_db, one["group"], "K1", "试验组")
        coding.save_coding_value(cls.coder_one_db, one["tags"], "K1", "b|a")
        coding.save_coding_value(cls.coder_one_db, one["sample"], "K1", "12")
        coding.save_coding_value(cls.coder_one_db, one["note"], "K1", "你好")
        coding.save_coding_value(cls.coder_one_db, one["group"], "K2", "对照组")
        coding.save_coding_value(cls.coder_one_db, one["tags"], "K2", "c")
        coding.save_coding_value(cls.coder_one_db, one["sample"], "K2", "12.5")
        coding.save_coding_value(cls.coder_one_db, one["note"], "K2", "稍后清空")

        # An earlier snapshot round wrote coder one's K2 note into the
        # consensus store through the real append path.
        coding_consensus.append_rater_record(
            cls.consensus_db, item_key="K2", field_key=cls.keys["note"],
            rater_id=CODER_ONE, value="稍后清空",
            source={"kind": coding_consensus.SNAPSHOT_SOURCE_KIND,
                    "_reviewflow_field": {"id": one["note"], "name": "备注",
                                          "dtype": "text", "options": [],
                                          "multi_select": False, "unit": ""}},
            rationale="")
        coding.save_coding_value(cls.coder_one_db, one["note"], "K2", "")

        # Coder two: normal cells plus one never-filled note; then their side
        # drifts - the tags dimension loses an option (real product edit), and
        # two stored values no longer match the owner definition.
        two = {"group": dim_for(cls.mapping_two, "group"),
               "sample": dim_for(cls.mapping_two, "sample"),
               "note": dim_for(cls.mapping_two, "note")}
        coding.update_dimension(cls.coder_two_db, dim_for(cls.mapping_two, "tags"),
                                options=["a", "b", "d"])
        cls.mapping_two, cls.issues_two, _ = coding_evidence.mapping(
            cls.coder_two_db, cls.owner_db)
        coding.save_coding_value(cls.coder_two_db, two["group"], "K1", "试验组")
        coding.save_coding_value(cls.coder_two_db, two["sample"], "K1", "12.5")
        coding.save_coding_value(cls.coder_two_db, two["note"], "K1", "world")
        coding.save_coding_value(cls.coder_two_db, two["group"], "K2", "对照组")
        coding.save_coding_value(cls.coder_two_db, two["sample"], "K2", "-3")
        with closing(sqlite3.connect(cls.coder_two_db)) as conn, conn:
            conn.execute(
                "UPDATE coding_values SET value='已废弃选项' "
                "WHERE dimension_id=? AND zotero_key='K2'", (two["group"],))
            conn.execute(
                "UPDATE coding_values SET value='not-a-number' "
                "WHERE dimension_id=? AND zotero_key='K2'", (two["sample"],))

        cls.raters = [
            {"rater_id": CODER_ONE, "store": cls.coder_one_db,
             "dimension_mapping": cls.mapping_one, "mapping_issues": cls.issues_one},
            {"rater_id": CODER_TWO, "store": cls.coder_two_db,
             "dimension_mapping": cls.mapping_two, "mapping_issues": cls.issues_two},
        ]

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self.result = coding_consensus.plan_personal_coding_snapshot(
            list(ITEM_KEYS), self.raters, coding_evidence.field_rows(self.owner_db),
            consensus_store=self.consensus_db)

    def _rows_by(self) -> dict[tuple[str, str, str], dict]:
        return {(row["rater_id"], row["item_key"], row["field_key"]): row
                for row in self.result["rows"]}

    def test_01_four_dtypes_convert_to_canonical_shapes(self):
        rows = self._rows_by()
        cases = [
            (CODER_ONE, "K1", "group", "试验组"),
            (CODER_ONE, "K1", "tags", ["a", "b"]),
            (CODER_ONE, "K1", "sample", 12),
            (CODER_ONE, "K2", "sample", 12.5),
            (CODER_ONE, "K1", "note", "你好"),
        ]
        for rater, item, name, expected in cases:
            row = rows.get((rater, item, self.keys[name]))
            self.assertIsNotNone(row, f"missing row {rater}/{item}/{name}")
            self.assertEqual(row["value"], expected)
            # 12 和 12.0 相等：整数写法存成整数还是小数，只能看存下来的类型。
            self.assertIs(type(row["value"]), type(expected), f"stored kind of {name}")

    def test_02_source_is_exactly_two_fixed_keys(self):
        owner_rows = {str(row.get("field_id") or row["id"]): row
                      for row in coding_evidence.field_rows(self.owner_db)}
        for row in self.result["rows"]:
            self.assertEqual(set(row["source"].keys()), {"kind", "_reviewflow_field"})
            self.assertEqual(row["source"]["kind"], "personal_coding_snapshot")
            expected = {key: owner_rows[row["field_key"]][key]
                        for key in ("id", "name", "dtype", "options", "multi_select", "unit")}
            self.assertEqual(row["source"]["_reviewflow_field"], expected)
            self.assertEqual(row["rationale"], "")

    def test_03_definition_drift_is_skipped_and_never_written(self):
        skipped = {(row["rater_id"], row["item_key"], row["field_key"]): row["reason"]
                   for row in self.result["skipped"]}
        for item in ITEM_KEYS:
            self.assertEqual(
                skipped.get((CODER_TWO, item, self.keys["tags"])), "definition_changed")
        rows = self._rows_by()
        for item in ITEM_KEYS:
            self.assertNotIn((CODER_TWO, item, self.keys["tags"]), rows)

    def test_04_cell_cleared_after_snapshot_is_reported(self):
        cleared = [(row["rater_id"], row["item_key"], row["field_key"])
                   for row in self.result["cleared"]]
        self.assertIn((CODER_ONE, "K2", self.keys["note"]), cleared)
        rows = self._rows_by()
        self.assertNotIn((CODER_ONE, "K2", self.keys["note"]), rows)

    def test_05_never_filled_cell_is_neither_row_nor_cleared(self):
        rows = self._rows_by()
        self.assertNotIn((CODER_TWO, "K2", self.keys["note"]), rows)
        cleared = [(row["rater_id"], row["item_key"], row["field_key"])
                   for row in self.result["cleared"]]
        self.assertNotIn((CODER_TWO, "K2", self.keys["note"]), cleared)

    def test_06_values_off_the_owner_definition_are_reported(self):
        skipped = {(row["rater_id"], row["item_key"], row["field_key"]): row["reason"]
                   for row in self.result["skipped"]}
        self.assertEqual(skipped.get((CODER_TWO, "K2", self.keys["group"])), "value_invalid")
        self.assertEqual(skipped.get((CODER_TWO, "K2", self.keys["sample"])), "value_invalid")
        rows = self._rows_by()
        self.assertNotIn((CODER_TWO, "K2", self.keys["group"]), rows)
        self.assertNotIn((CODER_TWO, "K2", self.keys["sample"]), rows)

    def test_07_deterministic_and_write_free(self):
        before_values = {
            "one": coding.get_coding_values_all(self.coder_one_db),
            "two": coding.get_coding_values_all(self.coder_two_db),
        }
        before_records = coding_consensus.list_rater_records(
            self.consensus_db, item_key="K2", field_key=self.keys["note"])
        first = json.dumps(self.result, sort_keys=True, ensure_ascii=False)
        # Borrowed connections must work exactly like paths.
        raters_conn = [
            {"rater_id": CODER_ONE, "store": sqlite3.connect(self.coder_one_db),
             "dimension_mapping": self.mapping_one, "mapping_issues": self.issues_one},
            {"rater_id": CODER_TWO, "store": sqlite3.connect(self.coder_two_db),
             "dimension_mapping": self.mapping_two, "mapping_issues": self.issues_two},
        ]
        # The borrowed connections are closed here: one left to the garbage collector keeps the
        # consensus file open, and the class folder cannot be removed while it is.
        consensus_conn = sqlite3.connect(self.consensus_db)
        try:
            second_result = coding_consensus.plan_personal_coding_snapshot(
                list(ITEM_KEYS), raters_conn, coding_evidence.field_rows(self.owner_db),
                consensus_store=consensus_conn)
        finally:
            consensus_conn.close()
            for entry in raters_conn:
                entry["store"].close()
        second = json.dumps(second_result, sort_keys=True, ensure_ascii=False)
        self.assertEqual(first, second)
        self.assertEqual(first, json.dumps(
            coding_consensus.plan_personal_coding_snapshot(
                list(ITEM_KEYS), self.raters, coding_evidence.field_rows(self.owner_db),
                consensus_store=self.consensus_db),
            sort_keys=True, ensure_ascii=False))
        after_values = {
            "one": coding.get_coding_values_all(self.coder_one_db),
            "two": coding.get_coding_values_all(self.coder_two_db),
        }
        self.assertEqual(before_values, after_values)
        self.assertEqual(before_records, coding_consensus.list_rater_records(
            self.consensus_db, item_key="K2", field_key=self.keys["note"]))

    def test_08_row_shape_is_what_the_append_path_expects(self):
        row = self.result["rows"][0]
        self.assertEqual(
            set(row.keys()), {"item_key", "field_key", "rater_id", "value", "source", "rationale"})
        for row in self.result["rows"]:
            coding_consensus._json(row["value"])
            coding_consensus._json(row["source"])
        for row in self.result["skipped"]:
            self.assertEqual(set(row.keys()), {"item_key", "field_key", "rater_id", "reason"})
        for row in self.result["cleared"]:
            self.assertEqual(set(row.keys()), {"item_key", "field_key", "rater_id"})


if __name__ == "__main__":
    unittest.main()
