"""OS-aware Hancom Office HWP integration: open generated HWPX in HWP & Windows COM batch bridge."""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path

MAC_HANCOM_APP = Path("/Applications/Hancom Office HWP.app")


def get_hancom_status() -> dict:
    sys_name = platform.system()
    if sys_name == "Darwin":
        installed = MAC_HANCOM_APP.is_dir()
        return {
            "os": "macOS",
            "hancom_installed": installed,
            "app_path": str(MAC_HANCOM_APP) if installed else None,
            "can_open_hwp": installed,
            "can_com_convert": False,
            "mode_label": "macOS 한컴오피스 한글 앱 바로 띄우기" if installed else "macOS 한컴오피스 미설치 (다운로드만 가능)",
        }
    if sys_name == "Windows":
        has_win32com = False
        try:
            import win32com.client  # type: ignore  # noqa: F401
            has_win32com = True
        except Exception:
            has_win32com = False
        return {
            "os": "Windows",
            "hancom_installed": True,
            "app_path": "HWPFrame.HwpObject" if has_win32com else "os.startfile",
            "can_open_hwp": True,
            "can_com_convert": has_win32com,
            "mode_label": "Windows 한컴오피스 COM + 바로 띄우기 지원" if has_win32com else "Windows 기본 연결프로그램 띄우기 지원",
        }
    return {
        "os": sys_name,
        "hancom_installed": False,
        "app_path": None,
        "can_open_hwp": False,
        "can_com_convert": False,
        "mode_label": f"{sys_name} 환경 (HWPX 파일 저장 전용)",
    }


def open_in_hancom(file_path: Path, *, allowed_dir: Path) -> dict:
    """Safely launch a generated .hwpx file inside Hancom Office HWP."""
    resolved = file_path.resolve()
    allowed_resolved = allowed_dir.resolve()
    if allowed_resolved not in resolved.parents:
        raise PermissionError("허용된 outputs/ 경로 밖의 파일은 열 수 없습니다.")
    if not resolved.is_file():
        raise FileNotFoundError(f"파일을 찾을 수 없습니다: {resolved}")

    sys_name = platform.system()
    if sys_name == "Darwin":
        if not MAC_HANCOM_APP.is_dir():
            return {"opened": False, "error": "Hancom Office HWP.app을 찾을 수 없습니다.", "path": str(resolved)}
        proc = subprocess.run(
            ["open", "-a", str(MAC_HANCOM_APP), str(resolved)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return {
            "opened": proc.returncode == 0,
            "path": str(resolved),
            "stderr": proc.stderr.strip(),
        }
    if sys_name == "Windows":
        try:
            os.startfile(str(resolved))  # type: ignore[attr-defined]
            return {"opened": True, "path": str(resolved)}
        except OSError as exc:
            return {"opened": False, "path": str(resolved), "error": str(exc)}
    return {"opened": False, "path": str(resolved), "error": f"{sys_name}에서는 자동 실행을 지원하지 않습니다."}


def convert_hwp_to_hwpx_windows(hwp_path: Path, out_hwpx_path: Path) -> dict:
    """Convert .hwp to .hwpx using Windows Hancom COM automation (HWPFrame.HwpObject)."""
    if sys.platform != "win32":
        return {"converted": False, "error": "Windows 환경에서만 Hancom COM 일괄 변환이 지원됩니다."}
    try:
        import win32com.client  # type: ignore
    except ImportError:
        return {"converted": False, "error": "pywin32(win32com.client)가 설치되어 있지 않습니다."}

    hwp = None
    try:
        hwp = win32com.client.gencache.EnsureDispatch("HWPFrame.HwpObject")
        hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")
        hwp.Open(str(hwp_path.resolve()), "HWP", "")
        out_hwpx_path.parent.mkdir(parents=True, exist_ok=True)
        hwp.SaveAs(str(out_hwpx_path.resolve()), "HWPX", "")
        return {"converted": out_hwpx_path.is_file(), "output": str(out_hwpx_path)}
    except Exception as exc:
        return {"converted": False, "error": str(exc)}
    finally:
        if hwp is not None:
            try:
                hwp.Quit()
            except Exception:
                pass
