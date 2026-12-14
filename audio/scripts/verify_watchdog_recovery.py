"""Run the model-free recovery regression suite inside RUN_ISOLATED.sh."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone


SUITES = (
    "test_control_heartbeat_health.py",
    "test_control_heartbeat_receiver.py",
    "test_control_vision_envelope.py",
    "test_control_vision_bridge.py",
    "test_control_vision_health.py",
    "test_control_ble_service.py",
    "test_control_ble_health.py",
    "test_device_health.py",
    "test_watchdog_recovery_integration.py",
    "test_ui_polling.py",
    "test_broadcast_view.py",
    "test_ui_candidate_banner.py",
    "test_final_ui_contract.py",
    "test_ui_state_sync.py",
    "test_vision_watchdog_ui.py",
    "test_gas_watchdog_ui.py",
    "test_vision_heartbeat.py",
    "test_vision_heartbeat_reconnect.py",
    "test_vision_bridge.py",
    "test_vision_reset.py",
    "test_gas_watchdog.py",
    "test_esp32_ble_ui_service.py",
    "test_gas_status_fast_path.py",
    "test_dev_runtime_paths.py",
    "test_fast_path_ui_integration.py",
    "test_fast_path_ui_texts.py",
)


def main() -> int:
    if (os.environ.get("SAYFE_ISOLATED_DEV") != "1"
            or Path(__file__).resolve().parents[1] != Path("/work/source")
            or os.environ.get("SAYFE_DEV_ENABLE_HARDWARE") != "0"):
        raise SystemExit("Use the dedicated RUN_ISOLATED.sh runner.")
    source = Path("/work/source/tests")
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for filename in SUITES:
        if not (source / filename).is_file():
            raise SystemExit(f"Required regression suite missing: {filename}")
        suite.addTests(loader.discover(str(source), pattern=filename))
    output = Path("/work/scratch/verification")
    output.mkdir(parents=True, exist_ok=True)
    with (output / "python_regression.log").open("w", encoding="utf-8") as log:
        with redirect_stdout(log), redirect_stderr(log):
            result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    summary = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "suites": list(SUITES),
        "tests_run": result.testsRun,
        "failures": [{"test": str(test), "traceback": trace} for test, trace in result.failures],
        "errors": [{"test": str(test), "traceback": trace} for test, trace in result.errors],
        "skipped": [{"test": str(test), "reason": reason} for test, reason in result.skipped],
        "success": result.wasSuccessful() and not result.skipped,
        "scope": "Isolated mocks, temporary status files, local sockets, Flask API and GJS DOM harness; no live hardware",
    }
    (output / "python_regression.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    # Full tracebacks (which can include the entire HTML template) stay in the
    # evidence files; terminal output names the failing cases concisely.
    terminal = {**summary, "failures": [row["test"] for row in summary["failures"]],
                "errors": [row["test"] for row in summary["errors"]]}
    print(json.dumps(terminal, ensure_ascii=False, indent=2))
    return 0 if summary["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
