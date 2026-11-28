from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from core.env_config import AppConfig, StateUpdate
from core.secure_store import SecretStore


def _increment_state_in_process(data_dir: str, start_event) -> None:
    import time

    config = AppConfig(data_dir=Path(data_dir))
    if not start_event.wait(10):
        raise TimeoutError("parent did not release state writers")

    def mutate(state):
        current = int(state.get("process_counter", 0))
        time.sleep(0.2)
        state["process_counter"] = current + 1
        return StateUpdate(current + 1, True)

    config.update_state(mutate)


class TestAuditRegressions(unittest.TestCase):
    def test_state_update_is_serialized_across_processes(self):
        import multiprocessing

        with tempfile.TemporaryDirectory() as temp_dir:
            config = AppConfig(data_dir=Path(temp_dir))
            config.save_state({"users": {}, "orders": {}, "process_counter": 0})
            context = multiprocessing.get_context("spawn")
            start_event = context.Event()
            processes = [
                context.Process(target=_increment_state_in_process, args=(temp_dir, start_event))
                for _ in range(2)
            ]
            for process in processes:
                process.start()
            start_event.set()
            for process in processes:
                process.join(10)
                if process.is_alive():
                    process.terminate()
                    process.join()

            self.assertEqual([process.exitcode for process in processes], [0, 0])
            self.assertEqual(config.load_state().get("process_counter"), 2)

    def test_concurrent_duplicate_translation_shares_inflight_result(self):
        import threading
        import time
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch

        from core.translator_engine import TranslatorEngine

        with tempfile.TemporaryDirectory() as temp_dir:
            config = AppConfig(data_dir=Path(temp_dir))
            engine = TranslatorEngine(config)
            engine.disk_cache.get = lambda _key: None
            engine.disk_cache.put = lambda _key, _value: None
            engine.disk_cache.flush_if_needed = lambda: None
            entered = threading.Event()
            release = threading.Event()
            count_lock = threading.Lock()
            call_count = 0

            def blocked_pipeline(*_args):
                nonlocal call_count
                with count_lock:
                    call_count += 1
                entered.set()
                if not release.wait(3):
                    raise TimeoutError("test did not release translation pipeline")
                return "译文", "回译", "Mock", "mocked"

            with patch.object(engine, "_execute_translation_pipeline", side_effect=blocked_pipeline):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    first = pool.submit(engine.translate, "same request", "zh-CN", "ManualInput")
                    self.assertTrue(entered.wait(1), "first translation did not reach the mocked pipeline")
                    second = pool.submit(engine.translate, "same request", "zh-CN", "ManualInput")
                    time.sleep(0.05)
                    release.set()
                    results = [first.result(timeout=3), second.result(timeout=3)]

            self.assertEqual(call_count, 1, "identical in-flight requests must share one upstream call")
            self.assertEqual(results[0]["translated_text"], results[1]["translated_text"])
            self.assertEqual(len(config.list_wall_items(limit=10)), 1, "a coalesced request should archive once")

    def test_failed_inflight_translation_is_removed_and_can_be_retried(self):
        from unittest.mock import patch

        from core.translator_engine import TranslatorEngine

        with tempfile.TemporaryDirectory() as temp_dir:
            config = AppConfig(data_dir=Path(temp_dir))
            engine = TranslatorEngine(config)
            engine.disk_cache.get = lambda _key: None
            engine.disk_cache.put = lambda _key, _value: None
            engine.disk_cache.flush_if_needed = lambda: None
            request = {"raw_text": "retry this", "target_lang": "zh-CN", "trigger_source": "ManualInput"}

            with patch.object(engine, "_execute_translation_pipeline", side_effect=RuntimeError("test failure")):
                with self.assertRaisesRegex(RuntimeError, "test failure"):
                    engine.translate(**request)
            self.assertEqual(engine._inflight, {}, "failed request must not strand its in-flight Future")

            with patch.object(
                engine,
                "_execute_translation_pipeline",
                return_value=("成功", "retry this", "Mock", "retried"),
            ):
                result = engine.translate(**request)
            self.assertEqual(result["translated_text"], "成功")
            self.assertEqual(engine._inflight, {})

    @unittest.skipUnless(os.name == "posix", "POSIX file-mode regression")
    def test_sensitive_backups_are_created_with_private_mode(self):
        old_umask = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                store = SecretStore(root)
                store.set("api_key", "first-secret")
                store.set("api_key", "second-secret")

                config = AppConfig(data_dir=root)
                config.save_state({"users": {}, "orders": {}, "marker": "first"})
                config.save_state({"users": {}, "orders": {}, "marker": "second"})
                config.save_settings({"theme": "first"})
                config.save_settings({"theme": "second"})

                backups = (
                    store.backup_path,
                    config.state_file.with_suffix(config.state_file.suffix + ".bak"),
                    config.settings_file.with_suffix(config.settings_file.suffix + ".bak"),
                )
                modes = {path.name: stat.S_IMODE(path.stat().st_mode) for path in backups}
                self.assertEqual(modes, {path.name: 0o600 for path in backups})
        finally:
            os.umask(old_umask)

    def test_conflicting_legacy_api_key_is_preserved_and_reported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = AppConfig(data_dir=root)
            config.secret_store.set("custom_api_key", "vault-key-value")
            config.settings_file.write_text(
                json.dumps({"custom_api_key": "legacy-key-value", "theme": "dark"}),
                encoding="utf-8",
            )

            reloaded = AppConfig(data_dir=root)

            self.assertNotIn("custom_api_key", reloaded.settings)
            self.assertEqual(
                reloaded.secret_store.get("custom_api_key_legacy_conflict"),
                "legacy-key-value",
                "the conflicting legacy value must be recoverable from the secure store",
            )
            self.assertTrue(
                any("冲突" in warning for warning in reloaded.startup_warnings),
                "the user should be told that two different credential values were found",
            )
            toast = Mock()
            _show_warnings = __import__("main")._show_startup_warnings
            _show_warnings(SimpleNamespace(config=reloaded, _toast=toast))
            toast.warning.assert_called_once_with(reloaded.startup_warnings[0])
            persisted = json.loads(reloaded.settings_file.read_text(encoding="utf-8"))
            self.assertNotIn("custom_api_key", persisted)
            reloaded.clear_legacy_api_key_conflicts()
            self.assertEqual(reloaded.secret_store.get("custom_api_key_legacy_conflict"), "")
            self.assertEqual(reloaded.secret_store.get("custom_api_key"), "vault-key-value")


if __name__ == "__main__":
    unittest.main()
