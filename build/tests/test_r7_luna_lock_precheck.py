"""任务锁的可见性前置检查，使用单个后端上的独立连接。

未通过参与者或会话检查的请求不会取得任务锁。合法写请求保留任务锁至请求
结束，同一后端的正常读取可并发完成。启动时的数据目录独占由
test_r13_build_launcher_mode.py 单独验证。此处的 Uvicorn 使用独立临时数据目录。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
START_ATTEMPTS = 11
READY_TIMEOUT = 45.0

#: 属主有效 POST /decisions 体（DecisionIn 最小合法形状）
OWNER_BODY = json.dumps({"zotero_key": "L01KEY", "decision": "include",
                         "reason": "", "notes": "", "tags": None}).encode()
#: 非参与者体：必须是完整合法 JSON——体读完后 403/401 才由依赖鉴权发出
#: （体本身非法会先被 422 挡住，掩盖鉴权口径）
OUTSIDER_BODY = json.dumps({"zotero_key": "L01KEY",
                            "decision": "include"}).encode()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class _SlowBody:
    """向指定进程发送只带前缀体的 POST，挂起期间供调用方断言，再补完读响应。"""

    def __init__(self, port: int, token: str, task_id: str, body: bytes,
                 prefix: int = 12):
        self.path = f"/api/tasks/{task_id}/decisions"
        head = (
            f"POST {self.path} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Authorization: Bearer {token}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.sock.sendall(head + body[:prefix])
        self._rest = body[prefix:]

    def no_early_response(self, wait: float = 0.5) -> bool:
        """挂起期间服务器不得提前回包（体未读完前 403/401 不应发出）。"""
        self.sock.settimeout(wait)
        try:
            return self.sock.recv(1) == b""
        except socket.timeout:
            return True
        finally:
            self.sock.settimeout(10)

    def finish(self) -> tuple[int, str]:
        """补完请求体并读取完整响应，返回 (status, body)。"""
        self.sock.settimeout(15)
        self.sock.sendall(self._rest)
        chunks: list[bytes] = []
        try:
            while True:
                data = self.sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
        except socket.timeout:
            pass
        finally:
            self.sock.close()
        raw = b"".join(chunks)
        head, _, body = raw.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode("ascii", "replace")
        status = int(status_line.split()[1])
        return status, body.decode("utf-8", "replace")


class LunaLockPrecheckTests(unittest.TestCase):
    """L-01：取锁前必须完成『JWT 有效 + 任务可见性/参与者』检查。"""

    @classmethod
    def _start_uvicorn(cls, env) -> tuple[subprocess.Popen, int, httpx.Client]:
        """选择系统分配的空闲端口启动 uvicorn；进程早死/端口被抢则换口重试。"""
        last_err = ""
        for _attempt in range(START_ATTEMPTS):
            port = _free_port()
            with tempfile.NamedTemporaryFile(
                dir=env["COBOOKSHELF_DATA_DIR"], prefix="uvicorn-", suffix=".log", delete=False
            ) as errfile:
                proc = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "custom_backend.main:app",
                     "--host", "127.0.0.1", "--port", str(port),
                     "--log-level", "warning"],
                    cwd=str(REPO), env=env,
                    stdout=subprocess.DEVNULL, stderr=errfile)
            client = httpx.Client(base_url=f"http://127.0.0.1:{port}",
                                  timeout=10, trust_env=False)
            deadline = time.monotonic() + READY_TIMEOUT
            while True:
                if proc.poll() is not None:
                    client.close()
                    last_err = Path(errfile.name).read_text(
                        encoding="utf-8", errors="replace")[-1500:]
                    break  # 进程早死：换下一个端口重试
                if time.monotonic() > deadline:
                    client.close()
                    cls._stop_uvicorn(proc)
                    detail = Path(errfile.name).read_text(
                        encoding="utf-8", errors="replace")[-1500:]
                    last_err = f"uvicorn 端口 {port} {READY_TIMEOUT}s 未就绪: {detail}"
                    break
                try:
                    if client.get("/api/health").status_code == 200:
                        return proc, port, client
                except httpx.TransportError:
                    time.sleep(0.2)
        raise AssertionError(f"uvicorn 测试服务启动失败，末次诊断：{last_err}")

    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="rf_luna_l01_")
        cls.addClassCleanup(temporary.cleanup)
        cls.data_dir = temporary.name
        env = {**os.environ,
               "COBOOKSHELF_DATA_DIR": cls.data_dir,
               "REVIEWFLOW_MODE": "server",
               "PYTHONDONTWRITEBYTECODE": "1"}
        proc, cls.port, cls.client = cls._start_uvicorn(env)
        cls.addClassCleanup(cls._stop_uvicorn, proc)
        cls.addClassCleanup(cls.client.close)
        cls.tokens = {}
        for name in ("lunaowner1", "lunaoutsider1"):
            resp = cls.client.post("/api/auth/register", json={
                "username": name, "password": "LunaProbe-Passw0rd"})
            assert resp.status_code == 200, resp.text
            cls.tokens[name] = resp.json()["token"]
        created = cls.client.post("/api/tasks", headers={
            "Authorization": f"Bearer {cls.tokens['lunaowner1']}"},
            json={"name": "LunaLockProbe", "description": ""})
        assert created.status_code == 201, created.text
        cls.task_id = created.json()["task_id"]
        cls.lock_path = (Path(cls.data_dir) / "tasks" / cls.task_id
                         / f"{cls.task_id}.lock")

    @staticmethod
    def _stop_uvicorn(proc):
        if proc.poll() is None:
            if os.name == "nt":
                # The venv launcher can exit before Uvicorn releases its data lock.
                result = subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True, check=False, timeout=10,
                )
                if result.returncode and proc.poll() is None:
                    result.check_returncode()
            else:
                proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)

    def _auth(self, name: str) -> dict:
        return {"Authorization": f"Bearer {self.tokens[name]}"}

    def _owner_get(self):
        return self.client.get(
            f"/api/tasks/{self.task_id}/decisions",
            headers=self._auth("lunaowner1"))

    def test_l01_outsider_slow_body_takes_no_lock_owner_gets_200(self):
        # 基线：非参与者 403、属主 200（语义与 404/403 口径保持不变）
        self.assertEqual(
            self.client.get(f"/api/tasks/{self.task_id}/decisions",
                                headers=self._auth("lunaoutsider1")).status_code,
            403)
        self.assertEqual(self._owner_get().status_code, 200)
        # 非参与者慢体（12 字节前缀，复审同款）：期间不得出现锁文件
        slow = _SlowBody(self.port, self.tokens["lunaoutsider1"],
                         self.task_id, OUTSIDER_BODY)
        try:
            self.assertTrue(slow.no_early_response())
            appeared = False
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if self.lock_path.exists():
                    appeared = True
                    break
                time.sleep(0.05)
            self.assertFalse(appeared,
                             f"非参与者慢体期间出现任务锁：{self.lock_path}")
            self.assertEqual(self._owner_get().status_code, 200)
        finally:
            status, body = slow.finish()
        self.assertEqual(status, 403)  # 下游 require_user 统一口径
        self.assertIn("参与者", body)
        self.assertFalse(self.lock_path.exists())
        self.assertEqual(self._owner_get().status_code, 200)

    def test_l01_participant_keeps_the_lock_during_a_concurrent_read(self):
        self.assertFalse(self.lock_path.exists())
        slow = _SlowBody(self.port, self.tokens["lunaowner1"],
                         self.task_id, OWNER_BODY)
        try:
            appeared = False
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if self.lock_path.exists():
                    appeared = True
                    break
                time.sleep(0.05)
            self.assertTrue(appeared, "属主慢体期间锁文件未出现（锁语义被弱化）")
            self.assertEqual(self._owner_get().status_code, 200)
            self.assertTrue(self.lock_path.exists(), "并发读取结束时写请求仍持有任务锁")
        finally:
            status, _body = slow.finish()
        self.assertLess(status, 500)  # 合法体完成：正常业务响应（非 5xx）
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and self.lock_path.exists():
            time.sleep(0.05)
        self.assertFalse(self.lock_path.exists(), "请求结束后锁未释放")
        self.assertEqual(self._owner_get().status_code, 200)

    def test_l01_invalid_token_slow_body_never_takes_lock(self):
        """U5-P4 对照：无效 token 慢体不取锁，最终 401。"""
        slow = _SlowBody(self.port, "not-a-real-jwt",
                         self.task_id, OUTSIDER_BODY)
        try:
            time.sleep(0.5)
            self.assertFalse(self.lock_path.exists())
            self.assertEqual(self._owner_get().status_code, 200)
        finally:
            status, body = slow.finish()
        self.assertEqual(status, 401)
        self.assertIn("令牌", body)


if __name__ == "__main__":
    unittest.main()
