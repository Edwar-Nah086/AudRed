"""AudREd launcher and packaged smoke test."""
import sys
from pathlib import Path

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        try:
            from audred.selftest import run
            message = run()
            code = 0
        except Exception as error:
            message = f"FAIL: {type(error).__name__}: {error}"
            code = 1
        if "--report" in sys.argv:
            Path(sys.argv[sys.argv.index("--report") + 1]).write_text(message, encoding="utf-8")
        elif sys.stdout is not None:
            print(message)
        sys.exit(code)
    else:
        from audred.app import launch
        launch()
