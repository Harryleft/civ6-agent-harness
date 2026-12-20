from __future__ import annotations

import asyncio, glob, logging, os, re, socket, subprocess, sys, time
from dataclasses import dataclass
from pathlib import Path

from civ_mcp.platform_paths import single_save_directory, windows_steam_roots

log = logging.getLogger(__name__)
STEAM_APP_ID = "289070"
STEAM_PROCESS_LOG = Path.home() / "Library/Application Support/Steam/logs/gameprocess_log.txt"
MACOS_STEAM_BUNDLE = Path.home() / "Library/Application Support/Steam/Steam.AppBundle/Steam"
STEAM_RELEASE_TIMEOUT = 30.0
SINGLE_SAVE_DIR = single_save_directory()
SAVE_DIR = os.path.join(SINGLE_SAVE_DIR, "auto")
_PROCESS_NAMES = (
    ["Civ6_Exe_Child", "Civ6_Exe", "CivilizationVI", "Civ6"] if sys.platform == "darwin"
    else ["CivilizationVI.exe", "CivilizationVI_DX12.exe"] if sys.platform == "win32"
    else ["Civ6", "Civ6_Sub", "CivilizationVI"]
)
_PORT_POLL_TIMEOUT, _PORT_POLL_INTERVAL, _TUNER_PORT = 180, 3, 4318
_CIV6_REL_EXE = ("steamapps", "common", "Sid Meier's Civilization VI", "Base", "Binaries", "Win64Steam", "CivilizationVI.exe")

def _run(cmd: list[str], *, timeout: float = 5, text: bool = False):
    kw: dict = {"stdin": subprocess.DEVNULL, "capture_output": True, "timeout": timeout}
    if text:
        kw.update(text=True, errors="replace")
    return subprocess.run(cmd, **kw)

def _popen_detached(cmd: list[str]) -> None:
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def is_game_running() -> bool:
    for name in _PROCESS_NAMES:
        try:
            if sys.platform == "win32":
                if name.lower() in _run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/NH"], text=True).stdout.lower():
                    return True
            elif _run(["pgrep", "-x", name]).returncode == 0:
                return True
        except Exception:
            pass
    return False

def _dismiss_crash_dialog() -> bool:
    if sys.platform != "darwin":
        return False
    script = (
        'tell application "System Events"\ntry\nrepeat with appName in (name of every process)\n'
        'if appName contains "Problem Reporter" or appName contains "Civilization" then\ntell process appName\n'
        'if exists button "Ignore" of window 1 then\nclick button "Ignore" of window 1\nreturn "clicked"\n'
        'end if\nend tell\nend if\nend repeat\nend try\nend tell\nreturn "none"'
    )
    try:
        return "clicked" in _run(["osascript", "-e", script], text=True).stdout
    except Exception:
        return False

def _kill_game_sync() -> str:
    if not is_game_running():
        return "Civ 6 is not running."
    killed = False
    for name in _PROCESS_NAMES:
        try:
            if sys.platform == "win32":
                killed |= _run(["taskkill", "/F", "/IM", name], timeout=10, text=True).returncode == 0
            else:
                _run(["pkill", "-9", "-x", name], timeout=10)
        except Exception:
            pass
    if sys.platform == "win32" and not killed:
        return "WARNING: Could not kill game process."
    for delay in (2, 3):
        time.sleep(delay)
        if not is_game_running():
            return "Killed Civ 6."
    return "WARNING: Game process is still running."

def _wait_for_game_process(timeout: int = 30) -> int | None:
    for i in range(timeout):
        if is_game_running():
            return i
        time.sleep(1)
    return None

def _is_tuner_port_open() -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(2)
        s.connect(("127.0.0.1", _TUNER_PORT))
        return True
    except (ConnectionRefusedError, OSError):
        return False
    finally:
        s.close()

def _wait_for_tuner_port(timeout: int = _PORT_POLL_TIMEOUT) -> bool:
    for _ in range(max(1, int(timeout / _PORT_POLL_INTERVAL))):
        if _is_tuner_port_open():
            return True
        time.sleep(_PORT_POLL_INTERVAL)
    return _is_tuner_port_open()

def _find_game_exe_win32() -> str | None:
    if sys.platform != "win32":
        return None
    for steam_root in windows_steam_roots():
        vdf_path = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
        try:
            content = Path(vdf_path).read_text(encoding="utf-8") if os.path.isfile(vdf_path) else ""
            libs = [lib.replace("\\\\", "\\") for lib in re.findall(r'"path"\s+"([^"]+)"', content)]
            for root in (steam_root, *libs):
                if os.path.exists(exe := os.path.join(root, *_CIV6_REL_EXE)):
                    return exe
        except Exception as e:
            log.warning("Failed to parse libraryfolders.vdf: %s", e)
    default = os.path.expandvars(os.path.join(r"C:\Program Files (x86)\Steam", *_CIV6_REL_EXE))
    return default if os.path.exists(default) else None

def _steam_tracking_game() -> bool | None:
    if sys.platform != "darwin":
        return None
    try:
        with STEAM_PROCESS_LOG.open("rb") as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 131072))
            lines = stream.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if f"Remove {STEAM_APP_ID} from running list" in line:
            return False
        if f"AppID {STEAM_APP_ID} adding PID" in line:
            return True
    return None

def _wait_for_steam_release() -> str | None:
    if sys.platform != "darwin":
        return None
    deadline = time.monotonic() + STEAM_RELEASE_TIMEOUT
    while time.monotonic() < deadline:
        tracked = _steam_tracking_game()
        if tracked is False:
            return None
        if tracked is None:
            log.warning("Steam readiness unavailable; applying a 15s conservative grace, not a readiness guarantee")
            time.sleep(min(15, max(0, deadline - time.monotonic())))
            return None
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    return "FAILED: Steam still tracks Civ6 after exit; no launch submitted."

def _launch_windows_application(command: list[str]) -> None:
    try:
        import pythoncom, win32com.client
        pythoncom.CoInitialize()
        try:
            windows = win32com.client.Dispatch("{9BA05972-F6A8-11CF-A442-00A0C90A8F39}")
            desktop = windows.FindWindowSW(0, 0, 8, 0, 1)
            shell = desktop.Document.Application
            try:
                shell.ShellExecute(command[0], subprocess.list2cmdline(command[1:]), "", "open", 1)
            finally:
                del shell, desktop, windows
        finally:
            pythoncom.CoUninitialize()
    except Exception as exc:
        raise OSError(f"Windows desktop launch failed: {exc}") from exc

def _launch_game_sync() -> str:
    _dismiss_crash_dialogs_sync()
    if is_game_running():
        return ("Game already running, FireTuner port is open." if _is_tuner_port_open()
                else "Error: Civ6 is running but FireTuner is unavailable. EnableTuner and wait for startup, or explicitly use restart_and_load.")
    if release_error := _wait_for_steam_release():
        return release_error
    if sys.platform == "darwin":
        dispatch = _run(["open", f"steam://run/{STEAM_APP_ID}"], timeout=10)
        stderr = getattr(dispatch, "stderr", b"")
        detail = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else stderr
        steam_exe = MACOS_STEAM_BUNDLE / "Contents/MacOS/steam_osx"
        if dispatch.returncode and "error -600" in detail and steam_exe.is_file():
            _popen_detached([str(steam_exe), "-applaunch", STEAM_APP_ID])
        elif dispatch.returncode:
            return f"Error: Steam URL dispatch failed ({dispatch.returncode}): {detail.strip()}"
    elif sys.platform == "win32":
        steam_exe = next((os.path.join(r, "steam.exe") for r in windows_steam_roots() if os.path.isfile(os.path.join(r, "steam.exe"))), None)
        _launch_windows_application([steam_exe, "-applaunch", STEAM_APP_ID] if steam_exe else [f"steam://run/{STEAM_APP_ID}"])
    else:
        _popen_detached(["steam", "-applaunch", STEAM_APP_ID])
    log.info("Launched Civ 6 via Steam, waiting for process...")
    waited = _wait_for_game_process(timeout=60)
    if waited is None and sys.platform == "win32" and (exe := _find_game_exe_win32()):
        log.info("steam://run failed, trying direct exe: %s", exe)
        _launch_windows_application([exe])
        waited = _wait_for_game_process(timeout=60)
    if waited is None:
        return "FAILED: Game process not detected after launch. Check Steam."
    log.info("Game process started after %ds, waiting for FireTuner port...", waited)
    if _wait_for_tuner_port():
        return f"Game launched. Process started after {waited}s, FireTuner port is open."
    msg = f"FAILED: Game launched (process after {waited}s) but FireTuner port not detected within {_PORT_POLL_TIMEOUT}s."
    if sys.platform == "darwin":
        msg += " If the Aspyr LaunchPad is showing, configure Steam Launch Options to bypass it."
    return msg

def _dismiss_crash_dialogs_sync() -> list[str]:
    if sys.platform == "darwin":
        return ["Problem Reporter (clicked 'Ignore')"] if _dismiss_crash_dialog() else []
    if sys.platform != "win32":
        return []
    try:
        import win32con, win32gui
    except ImportError:
        return []
    dismissed: list[str] = []
    for title_substr, target_button in (("Unhandled Exception", "OK"), ("Firaxis Crash Reporter", "No")):
        matches: list[int] = []
        try:
            win32gui.EnumWindows(lambda h, r: (r.append(h) if win32gui.IsWindowVisible(h) and title_substr in win32gui.GetWindowText(h) else None) or True, matches)
        except Exception:
            continue
        for hwnd in matches:
            buttons: list[int] = []
            try:
                win32gui.EnumChildWindows(hwnd, lambda c, b: (b.append(c) if win32gui.GetWindowText(c).replace("&", "") == target_button else None) or True, buttons)
                if buttons:
                    win32gui.SendMessage(buttons[0], win32con.BM_CLICK, 0, 0)
                    title = win32gui.GetWindowText(hwnd)
                    dismissed.append(f"{title} (clicked '{target_button}')")
                    log.info("Dismissed crash dialog: '%s' -> clicked '%s'", title, target_button)
            except Exception as e:
                log.debug("Failed to click '%s': %s", target_button, e)
    return dismissed

def list_autosaves(limit: int = 10) -> list[str]:
    saves = sorted(glob.glob(os.path.join(SAVE_DIR, "AutoSave_*.Civ6Save")), key=os.path.getmtime, reverse=True)
    return [os.path.basename(s).replace(".Civ6Save", "") for s in saves[:limit]]

def get_latest_autosave() -> str | None: return (list_autosaves(1) or [None])[0]
async def dismiss_crash_dialogs() -> list[str]: return await asyncio.to_thread(_dismiss_crash_dialogs_sync)
async def kill_game() -> str: return await asyncio.to_thread(_kill_game_sync)
async def launch_game() -> str: return await asyncio.to_thread(_launch_game_sync)

@dataclass(frozen=True)
class ProcessResult:
    confirmed: bool
    message: str

async def stop_game() -> ProcessResult:
    msg = await kill_game()
    return ProcessResult(not await asyncio.to_thread(is_game_running), msg)

async def start_game() -> ProcessResult:
    msg = await launch_game()
    return ProcessResult(await asyncio.to_thread(is_game_running) and await asyncio.to_thread(_wait_for_tuner_port, timeout=30), msg)

async def restart_and_load(save_name: str | None = None) -> str:
    from civ_mcp.connection import GameConnection
    from civ_mcp.game_state import GameState
    conn = GameConnection()
    try:
        return await GameState(conn).restart_and_load(save_name)
    finally:
        await conn.disconnect()
