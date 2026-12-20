"""Run the installed Streamlit CLI with a local stop signal for the measurement script."""

import _thread
import faulthandler
import os
from pathlib import Path
import runpy
import sys
import threading
import time


def stop_on_request(marker: Path) -> None:
    while not marker.exists():
        if marker.with_name("ready").exists():
            faulthandler.cancel_dump_traceback_later()
            break
        time.sleep(0.1)
    while not marker.exists():
        time.sleep(0.1)
    _thread.interrupt_main()  # Deliver SIGINT to Streamlit's normal shutdown handler.


if __name__ == "__main__":
    root = Path(os.environ["CAREER_OS_ROOT"]).resolve()
    if (root.parent != Path(__file__).resolve().parents[1] / "local"
            or not root.name.startswith("lifecycle-")):
        sys.exit("Use measure-startup.ps1 with an isolated root.")
    threading.Thread(target=stop_on_request, args=(root / "stop",), daemon=True).start()
    faulthandler.dump_traceback_later(10)
    runpy.run_module("streamlit", run_name="__main__", alter_sys=True)
