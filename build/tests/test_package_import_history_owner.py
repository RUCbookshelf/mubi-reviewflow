# -*- coding: utf-8 -*-
"""任务包恢复后，属主自己的导入历史必须仍可读、原件仍可下载。

导入历史行按「任务 + 属主的完整用户名」写入并精确匹配读取。恢复任务包时，
这个键是**账号身份**，不能被改写成成员库的文件名 slug：邮箱式用户名
（``alice@example.test``）的 slug 是 ``aliceexample.test``，一旦被改写，
属主恢复自己的包后就看不到导入历史、下载不了原件。成员登记名同理。

运行：
    python -m pytest build/tests/test_package_import_history_owner.py -q
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

fixture = tempfile.TemporaryDirectory(prefix="rf_package_history_owner_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import import_history  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import task_package_api  # noqa: E402
from custom_backend import main as main_module  # noqa: E402
from custom_backend.main import COLLABORATION_STORE_CORRUPT_MESSAGE, DATA_DIR, app  # noqa: E402

OWNER = "alice@example.test"          # slug: aliceexample.test
OWNER_SLUG = "aliceexample.test"
PLAIN = "plaincarol"
OTHER = "other.account@example.test"
MEMBER = "member.dave@example.test"
LOOKALIKE = "aliceexample.test"       # 与属主 slug 完全同名：注册必须被拒绝
NEAR_LOOKALIKE = "aliceexample.test1"

_RIS = (
    "TY  - JOUR\nID  - item-1\nTI  - Title (P001)\nAU  - Author0, T\nPY  - 2000\n"
    "DO  - 10.5555/example.distinct.1\nER  - \n\n"
    "TY  - JOUR\nID  - item-2\nTI  - [Trial]\nAU  - Author1, T\nPY  - 2001\n"
    "DO  - 10.5555/example.distinct.2\nER  - \n\n"
).encode("utf-8")
_RIS_SHA256 = hashlib.sha256(_RIS).hexdigest()


def _untyped_archive(package: bytes) -> bytes:
    """Simulate an older package that did not request a transfer of custody."""
    data = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(package)) as source, zipfile.ZipFile(data, "w") as result:
        for name in source.namelist():
            content = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(content)
                assert manifest.pop("package_type") == "handoff"
                content = json.dumps(manifest).encode("utf-8")
            result.writestr(name, content)
    return data.getvalue()


class _PackageHistoryBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.accounts: dict[str, dict] = {}
        for name in (OWNER, PLAIN, OTHER, MEMBER, NEAR_LOOKALIKE):
            try:
                user = auth_mod.create_user(name, "Package-History-Test-2026")
            except auth_mod.AuthError:
                user = auth_mod.get_user(name)
            cls.accounts[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"]),
            }

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def auth(self, username: str) -> dict:
        return {"Authorization": "Bearer " + self.accounts[username]["token"]}

    def create_task(self, username: str, name: str) -> str:
        response = self.client.post("/api/tasks", json={"name": name}, headers=self.auth(username))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["task_id"]

    def import_ris(self, username: str, task_id: str) -> str:
        response = self.client.post(
            f"/api/tasks/{task_id}/import", files={"file": ("distinct.ris", _RIS)},
            headers=self.auth(username))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["import_id"]

    def export(self, username: str, task_id: str, *, include_search: bool = False) -> bytes:
        response = self.client.post(
            f"/api/tasks/{task_id}/package/export",
            json={"include_pdfs": False, "include_search": include_search},
            headers=self.auth(username))
        self.assertEqual(response.status_code, 200, response.text)
        return response.content

    def restore(self, username: str, package: bytes) -> dict:
        digest = hashlib.sha256(package).hexdigest()
        response = self.client.post(
            "/api/tasks/import-package", files={"package": ("package.zip", package, "application/zip")},
            data={"preview_sha256": digest}, headers=self.auth(username))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def assert_history_readable(self, username: str, task_id: str, import_id: str) -> None:
        """属主视角：历史列表有这一条，原件逐字节一致。"""
        base = f"/api/tasks/{task_id}/import-history"
        listed = self.client.get(base, headers=self.auth(username))
        self.assertEqual(listed.status_code, 200, listed.text)
        imports = listed.json()["imports"]
        self.assertEqual([item["id"] for item in imports], [import_id])
        self.assertEqual(imports[0]["files"][0]["sha256"], _RIS_SHA256)
        downloaded = self.client.get(f"{base}/{import_id}/files/0", headers=self.auth(username))
        self.assertEqual(downloaded.status_code, 200, downloaded.text[:200])
        self.assertEqual(downloaded.content, _RIS)

    @staticmethod
    def task_dir(task_id: str) -> Path:
        info = tasks_mod.find_task(task_id, DATA_DIR)
        assert info is not None
        return info.dir

    def history_rows(self, task_id: str) -> list[tuple[str, str]]:
        with closing(sqlite3.connect(str(self.task_dir(task_id) / "import_history.sqlite3"))) as conn:
            return sorted(conn.execute("SELECT task_id, screener FROM imports").fetchall())

    def registered_screeners(self, task_id: str) -> list[str]:
        payload = json.loads((self.task_dir(task_id) / "task.json").read_text(encoding="utf-8"))
        return payload["screeners"]


class SameAccountRestore(_PackageHistoryBase):
    def _roundtrip(self, username: str, label: str) -> tuple[str, str, bytes]:
        task_id = self.create_task(username, f"history-{label}")
        import_id = self.import_ris(username, task_id)
        package = self.export(username, task_id)
        return task_id, import_id, package

    def test_email_username_reads_history_after_restoring_own_package(self):
        _source, import_id, package = self._roundtrip(OWNER, "email")
        restored = self.restore(OWNER, package)
        new_task = restored["task_id"]

        self.assert_history_readable(OWNER, new_task, import_id)
        # 历史键与成员登记名都是账号身份，不是库文件名。
        self.assertEqual(self.history_rows(new_task), [(new_task, OWNER)])
        self.assertEqual(self.registered_screeners(new_task), [OWNER])
        self.assertEqual(restored["member_slug_map"], {OWNER_SLUG: OWNER_SLUG})

    def test_plain_username_gets_the_same_result(self):
        _source, import_id, package = self._roundtrip(PLAIN, "plain")
        new_task = self.restore(PLAIN, package)["task_id"]

        self.assert_history_readable(PLAIN, new_task, import_id)
        self.assertEqual(self.history_rows(new_task), [(new_task, PLAIN)])
        self.assertEqual(self.registered_screeners(new_task), [PLAIN])

    def test_repeated_restore_and_second_backup_stay_readable(self):
        _source, import_id, package = self._roundtrip(OWNER, "again")
        first = self.restore(OWNER, package)["task_id"]
        second = self.restore(OWNER, package)["task_id"]
        self.assert_history_readable(OWNER, first, import_id)
        self.assert_history_readable(OWNER, second, import_id)

        # 恢复出的任务再备份一次：第二代包仍带展示名，恢复后照样可读。
        second_package = self.export(OWNER, first, include_search=True)
        with zipfile.ZipFile(io.BytesIO(second_package)) as archive:
            sanitized = json.loads(archive.read("task.sanitized.json").decode("utf-8"))
        self.assertEqual(sanitized["screeners"], [OWNER])
        third = self.restore(OWNER, second_package)["task_id"]
        self.assert_history_readable(OWNER, third, import_id)
        self.assertEqual(self.registered_screeners(third), [OWNER])


class IsolationAfterRestore(_PackageHistoryBase):
    def setUp(self):
        task_id = self.create_task(OWNER, self._testMethodName)
        self.import_id = self.import_ris(OWNER, task_id)
        self.task_id = self.restore(OWNER, self.export(OWNER, task_id))["task_id"]
        self.base = f"/api/tasks/{self.task_id}/import-history"

    def test_account_named_like_the_owner_slug_cannot_register(self):
        # 恢复映射把「导入者本人的 slug」还原成导入者用户名，唯一性靠的就是这条闸，
        # 且与注册先后无关：先有 slug 同名账号时，邮箱式用户名同样被拒。
        with self.assertRaises(auth_mod.AuthError):
            auth_mod.create_user(LOOKALIKE, "Package-History-Test-2026")
        with tempfile.TemporaryDirectory(prefix="rf_package_history_order_") as fresh, \
                mock.patch.dict(os.environ, {"COBOOKSHELF_DATA_DIR": fresh}):
            auth_mod.create_user(LOOKALIKE, "Package-History-Test-2026")
            with self.assertRaises(auth_mod.AuthError):
                auth_mod.create_user(OWNER, "Package-History-Test-2026")

    def test_unrelated_and_lookalike_accounts_cannot_read_the_history(self):
        # 非参与者：列表与下载都在任务参与闸被拒（403），到不了作用域比对。
        for username in (OTHER, NEAR_LOOKALIKE):
            with self.subTest(username=username):
                listed = self.client.get(self.base, headers=self.auth(username))
                self.assertEqual(listed.status_code, 403, listed.text)
                downloaded = self.client.get(
                    f"{self.base}/{self.import_id}/files/0", headers=self.auth(username))
                self.assertEqual(downloaded.status_code, 403, downloaded.text[:200])

    def test_member_cannot_borrow_the_owner_scope(self):
        invited = self.client.post(
            f"/api/tasks/{self.task_id}/collaboration/invite",
            json={"username": MEMBER, "role": "coder"}, headers=self.auth(OWNER))
        self.assertEqual(invited.status_code, 201, invited.text)

        own = self.client.get(self.base, headers=self.auth(MEMBER))
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()["imports"], [])
        borrowed = self.client.get(
            self.base, params={"screener": OWNER}, headers=self.auth(MEMBER))
        self.assertEqual(borrowed.status_code, 403, borrowed.text[:200])
        downloaded = self.client.get(
            f"{self.base}/{self.import_id}/files/0", headers=self.auth(MEMBER))
        self.assertEqual(downloaded.status_code, 404, downloaded.text[:200])
        # 属主本人不受影响。
        self.assert_history_readable(OWNER, self.task_id, self.import_id)


class SlugKeyedHistoryFromOlderRestores(_PackageHistoryBase):
    """旧版恢复把属主的历史键和登记名都写成了 slug；这样的任务再导出的包。"""

    def setUp(self):
        task_id = self.create_task(OWNER, self._testMethodName)
        self.import_id = self.import_ris(OWNER, task_id)
        old_restored = self.restore(OWNER, self.export(OWNER, task_id))["task_id"]
        task_dir = self.task_dir(old_restored)
        with closing(sqlite3.connect(str(task_dir / "import_history.sqlite3"))) as conn, conn:
            conn.execute("UPDATE imports SET screener=?", (OWNER_SLUG,))
        payload = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
        payload["screeners"] = [OWNER_SLUG]
        (task_dir / "task.json").write_bytes(
            (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        self.package = self.export(OWNER, old_restored)
        with closing(sqlite3.connect(str(self.task_dir(old_restored) / "import_history.sqlite3"))) as conn:
            assert conn.execute("SELECT screener FROM imports").fetchall() == [(OWNER_SLUG,)]

    def test_importer_gets_back_history_keyed_by_their_own_slug(self):
        with zipfile.ZipFile(io.BytesIO(self.package)) as archive:
            sanitized = json.loads(archive.read("task.sanitized.json").decode("utf-8"))
        self.assertEqual(sanitized["screeners"], [OWNER_SLUG])

        restored = self.restore(OWNER, self.package)
        new_task = restored["task_id"]
        self.assert_history_readable(OWNER, new_task, self.import_id)
        self.assertEqual(self.history_rows(new_task), [(new_task, OWNER)])
        self.assertEqual(self.registered_screeners(new_task), [OWNER])
        # 幂等：同一个包再恢复一次，结果相同。
        again = self.restore(OWNER, self.package)["task_id"]
        self.assert_history_readable(OWNER, again, self.import_id)

    def test_other_importer_leaves_unproven_keys_untouched_and_reports(self):
        for package, registered in ((_untyped_archive(self.package), OWNER_SLUG),
                                    (self.package, OTHER)):
            with self.subTest(registered=registered):
                with self.assertLogs(task_package_api.__name__, level="WARNING") as logs:
                    restored = self.restore(OTHER, package)
                new_task = restored["task_id"]
                self.assertEqual(self.history_rows(new_task), [(new_task, OWNER_SLUG)])
                self.assertEqual(self.registered_screeners(new_task), [registered])
                listed = self.client.get(f"/api/tasks/{new_task}/import-history", headers=self.auth(OTHER))
                self.assertEqual(listed.status_code, 200, listed.text)
                self.assertEqual(listed.json()["imports"], [])
                self.assertTrue(any(OWNER_SLUG in line for line in logs.output), logs.output)
                downloaded = self.client.get(f"/api/tasks/{new_task}/import-history/{self.import_id}/files/0",
                                             headers=self.auth(OTHER))
                self.assertEqual(downloaded.status_code, 404, downloaded.text[:200])
                self.assertEqual(self.history_rows(new_task), [(new_task, OWNER_SLUG)])


class ReadTimeHealOfSlugKeyedHistory(_PackageHistoryBase):
    """旧版恢复留在盘上的 slug 键：请求者来读时就地、幂等地改回本人用户名。"""

    GHOST = "ghost.account.test"        # 对不上任何账号的历史键

    def old_shape_task(self, suffix: str = "") -> tuple[str, str]:
        """恢复一次，再把历史行与登记名改回旧版恢复留下的样子。"""
        task_id = self.create_task(OWNER, self._testMethodName + suffix)
        import_id = self.import_ris(OWNER, task_id)
        restored = self.restore(OWNER, self.export(OWNER, task_id))["task_id"]
        task_dir = self.task_dir(restored)
        with closing(sqlite3.connect(str(task_dir / "import_history.sqlite3"))) as conn, conn:
            conn.execute("UPDATE imports SET screener=?", (OWNER_SLUG,))
        payload = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
        payload["screeners"] = [OWNER_SLUG]
        (task_dir / "task.json").write_bytes(
            (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return restored, import_id

    def owner(self) -> dict:
        return {"user_id": self.accounts[OWNER]["user_id"], "username": OWNER}

    def test_owner_read_heals_rows_in_place_and_is_idempotent(self):
        task_id, import_id = self.old_shape_task()
        self.assertEqual(self.history_rows(task_id), [(task_id, OWNER_SLUG)])

        listed = self.client.get(f"/api/tasks/{task_id}/import-history", headers=self.auth(OWNER))
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([item["id"] for item in listed.json()["imports"]], [import_id])
        self.assertEqual(self.history_rows(task_id), [(task_id, OWNER)])
        # 自愈只改历史行；成员登记名不动（它在再恢复时才会回到展示名）。
        self.assertEqual(self.registered_screeners(task_id), [OWNER_SLUG])
        downloaded = self.client.get(
            f"/api/tasks/{task_id}/import-history/{import_id}/files/0", headers=self.auth(OWNER))
        self.assertEqual(downloaded.status_code, 200, downloaded.text[:200])
        self.assertEqual(downloaded.content, _RIS)

        # 第二次：零行变更，库里每一行都与第一次读之后相同。
        info = tasks_mod.find_task(task_id, DATA_DIR)
        self.assertEqual(task_package_api.heal_import_history_owner(info, self.owner()), 0)
        self.assertEqual(self.history_rows(task_id), [(task_id, OWNER)])
        self.assert_history_readable(OWNER, task_id, import_id)

    def test_download_route_heals_without_a_prior_list(self):
        task_id, import_id = self.old_shape_task()
        downloaded = self.client.get(
            f"/api/tasks/{task_id}/import-history/{import_id}/files/0", headers=self.auth(OWNER))
        self.assertEqual(downloaded.status_code, 200, downloaded.text[:200])
        self.assertEqual(downloaded.content, _RIS)
        self.assertEqual(self.history_rows(task_id), [(task_id, OWNER)])

    def test_heal_needs_the_account_table_to_rule_out_an_account_named_like_the_slug(self):
        task_id, import_id = self.old_shape_task()
        base = f"/api/tasks/{task_id}/import-history"
        for unavailable in (None, True):
            with self.subTest(account_named_slug=unavailable):
                with mock.patch.object(task_package_api, "_account_named", return_value=unavailable):
                    listed = self.client.get(base, headers=self.auth(OWNER))
                self.assertEqual(listed.status_code, 200, listed.text)
                self.assertEqual(listed.json()["imports"], [])
                self.assertEqual(self.history_rows(task_id), [(task_id, OWNER_SLUG)])
        # 没有同名账号：三条都成立，改回。
        listed = self.client.get(base, headers=self.auth(OWNER))
        self.assertEqual([item["id"] for item in listed.json()["imports"]], [import_id])

    def test_plain_username_and_missing_or_damaged_history_database_are_left_alone(self):
        plain_task = self.create_task(PLAIN, self._testMethodName + "-plain")
        self.import_ris(PLAIN, plain_task)
        self.assertEqual(task_package_api.heal_import_history_owner(
            tasks_mod.find_task(plain_task, DATA_DIR),
            {"user_id": self.accounts[PLAIN]["user_id"], "username": PLAIN}), 0)

        empty = tasks_mod.find_task(self.create_task(OWNER, self._testMethodName + "-empty"), DATA_DIR)
        history = empty.dir / "import_history.sqlite3"
        self.assertFalse(history.exists())
        self.assertEqual(task_package_api.heal_import_history_owner(empty, self.owner()), 0)
        self.assertFalse(history.exists())

        task_id, _import_id = self.old_shape_task()
        history = self.task_dir(task_id) / "import_history.sqlite3"
        history.write_bytes(b"not a sqlite database\n" * 32)
        self.assertEqual(task_package_api.heal_import_history_owner(
            tasks_mod.find_task(task_id, DATA_DIR), self.owner()), 0)

    def test_heal_failure_does_not_break_the_read(self):
        # 对照：同样的旧形状任务，自愈正常时读取后行已改回。
        control, _control_import = self.old_shape_task()
        self.client.get(f"/api/tasks/{control}/import-history", headers=self.auth(OWNER))
        self.assertEqual(self.history_rows(control), [(control, OWNER)])
        # 自愈失败：读取照常返回，数据保持原样。
        task_id, _import_id = self.old_shape_task("-failing")
        with mock.patch.object(task_package_api, "_account_named",
                               side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertLogs(task_package_api.__name__, level="WARNING") as logs:
                listed = self.client.get(
                    f"/api/tasks/{task_id}/import-history", headers=self.auth(OWNER))
        self.assertTrue(any("自愈失败" in line for line in logs.output), logs.output)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["imports"], [])
        self.assertEqual(self.history_rows(task_id), [(task_id, OWNER_SLUG)])

    def test_unassigned_keys_are_kept_and_reported_once(self):
        task_id, import_id = self.old_shape_task()
        import_history.save_import(
            self.task_dir(task_id) / "import_history.sqlite3", task_id=task_id,
            screener=self.GHOST, import_type="single", stats={"imported": 1},
            files=[("ghost.ris", b"TY  - JOUR\n")])
        with self.assertLogs(task_package_api.__name__, level="WARNING") as logs:
            for _attempt in (1, 2):
                listed = self.client.get(
                    f"/api/tasks/{task_id}/import-history", headers=self.auth(OWNER))
                self.assertEqual([item["id"] for item in listed.json()["imports"]], [import_id])
        self.assertEqual(self.history_rows(task_id), sorted([(task_id, OWNER), (task_id, self.GHOST)]))
        reported = [line for line in logs.output if self.GHOST in line]
        self.assertEqual(len(reported), 1, logs.output)
        healed = [line for line in logs.output if "自愈：" in line]
        self.assertEqual(len(healed), 1, logs.output)

    def test_other_accounts_neither_trigger_nor_benefit_from_the_heal(self):
        task_id, import_id = self.old_shape_task()
        base = f"/api/tasks/{task_id}/import-history"
        listed = self.client.get(base, headers=self.auth(OTHER))
        self.assertEqual(listed.status_code, 403, listed.text)
        invited = self.client.post(
            f"/api/tasks/{task_id}/collaboration/invite",
            json={"username": MEMBER, "role": "coder"}, headers=self.auth(OWNER))
        self.assertEqual(invited.status_code, 201, invited.text)
        own = self.client.get(base, headers=self.auth(MEMBER))
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()["imports"], [])
        borrowed = self.client.get(base, params={"screener": OWNER}, headers=self.auth(MEMBER))
        self.assertEqual(borrowed.status_code, 403, borrowed.text[:200])
        downloaded = self.client.get(f"{base}/{import_id}/files/0", headers=self.auth(MEMBER))
        self.assertEqual(downloaded.status_code, 404, downloaded.text[:200])
        # 成员读过了，行仍是旧键；只有属主本人来读才改回。
        self.assertEqual(self.history_rows(task_id), [(task_id, OWNER_SLUG)])
        self.assert_history_readable(OWNER, task_id, import_id)


class HealOnlyAfterAuthorization(_PackageHistoryBase):
    """自愈只在参与者鉴权确认通过之后才写。"""

    def slug_keyed_package(self) -> tuple[bytes, str]:
        """A 的旧式包：历史行键与登记名都是 A 的 slug（旧版恢复留下的样子）。"""
        task_id = self.create_task(OWNER, self._testMethodName)
        import_id = self.import_ris(OWNER, task_id)
        restored = self.restore(OWNER, self.export(OWNER, task_id))["task_id"]
        task_dir = self.task_dir(restored)
        with closing(sqlite3.connect(str(task_dir / "import_history.sqlite3"))) as conn, conn:
            conn.execute("UPDATE imports SET screener=?", (OWNER_SLUG,))
        payload = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
        payload["screeners"] = [OWNER_SLUG]
        (task_dir / "task.json").write_bytes(
            (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return _untyped_archive(self.export(OWNER, restored)), import_id

    def setUp(self):
        package, self.import_id = self.slug_keyed_package()
        # 另一个账号恢复了 A 的包：历史行键仍是 A 的 slug，而 A 不是这个任务的参与者
        # （任务目录里带着 A 的成员库文件）。
        self.task_id = self.restore(OTHER, package)["task_id"]
        self.base = f"/api/tasks/{self.task_id}/import-history"
        self.assertEqual(self.history_rows(self.task_id), [(self.task_id, OWNER_SLUG)])

    def corrupt_collaboration_store(self) -> None:
        store = self.task_dir(self.task_id) / "collaboration.db"
        for suffix in ("-wal", "-shm"):
            Path(str(store) + suffix).unlink(missing_ok=True)
        store.write_bytes(b"this is not a sqlite database at all")

    def test_non_participant_is_refused_before_any_heal(self):
        listed = self.client.get(self.base, headers=self.auth(OWNER))
        self.assertEqual(listed.status_code, 403, listed.text)
        downloaded = self.client.get(f"{self.base}/{self.import_id}/files/0", headers=self.auth(OWNER))
        self.assertEqual(downloaded.status_code, 403, downloaded.text[:200])
        self.assertEqual(self.history_rows(self.task_id), [(self.task_id, OWNER_SLUG)])

    def test_no_heal_while_participation_cannot_be_verified(self):
        # desktop 模式下协作库损坏：请求闸按「可能参与者」放行读取，但此时核验不了
        # 身份——读取照旧走各自的降级口径（损坏指引），自愈一行都不能写。
        self.corrupt_collaboration_store()
        repair_guidance = {"detail": COLLABORATION_STORE_CORRUPT_MESSAGE}
        with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "desktop"}):
            info = tasks_mod.find_task(self.task_id, DATA_DIR)
            self.assertTrue(main_module._probable_task_participant(info, self.accounts[OWNER]))
            listed = self.client.get(self.base, headers=self.auth(OWNER))
            downloaded = self.client.get(
                f"{self.base}/{self.import_id}/files/0", headers=self.auth(OWNER))
            owner_listed = self.client.get(self.base, headers=self.auth(OTHER))
            owner_downloaded = self.client.get(
                f"{self.base}/{self.import_id}/files/0", headers=self.auth(OTHER))
        for response in (listed, downloaded, owner_listed, owner_downloaded):
            self.assertEqual(response.status_code, 409, response.text[:200])
            self.assertEqual(response.json(), repair_guidance)
        self.assertEqual(self.history_rows(self.task_id), [(self.task_id, OWNER_SLUG)])


if __name__ == "__main__":
    unittest.main()
