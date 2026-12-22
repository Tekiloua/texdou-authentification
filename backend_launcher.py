"""Lanceur console pour l'exécutable PyInstaller de TEXDOU."""
import multiprocessing
import runpy
import sys
import traceback


def _pause_after_failure() -> None:
    print("\n" + "=" * 58, file=sys.stderr)
    print("ERREUR FATALE - BACKEND TEXDOU", file=sys.stderr)
    print("=" * 58, file=sys.stderr)
    try:
        input("Appuyez sur Entrée pour fermer cette fenêtre...")
    except (EOFError, KeyboardInterrupt):
        pass


def main() -> int:
    multiprocessing.freeze_support()
    try:
        runpy.run_module("run", run_name="__main__", alter_sys=True)
    except KeyboardInterrupt:
        return 0
    except SystemExit as exc:
        code = exc.code
        if code is None or code == 0:
            return 0
        if isinstance(code, str):
            print(code, file=sys.stderr)
            return_code = 1
        elif isinstance(code, int):
            return_code = code
        else:
            print(repr(code), file=sys.stderr)
            return_code = 1
        _pause_after_failure()
        return return_code
    except BaseException:
        traceback.print_exc(file=sys.stderr)
        _pause_after_failure()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
