# -*- coding: utf-8 -*-
"""WebUI「环境」弹窗的探测缓存与后台安装任务管理（零显存占用、无终端交互）。"""

from __future__ import annotations

import glob
import importlib.metadata
import importlib.util
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .toolsmgr import FFMPEG_DOWNLOAD_URL, detect_ffmpeg_tools, install_ffmpeg_windows

GPU_PACKAGES = (
    'cupy-cuda12x',
    'pynvvideocodec',
    'nvidia-cuda-nvrtc-cu12',
    'nvidia-cuda-runtime-cu12',
)
MIN_CUDA12_DRIVER = 528.0
NVIDIA_DRIVER_URL = 'https://www.nvidia.cn/geforce/drivers/'
LOW_DISK_GB = 20.0
REQUIREMENTS_GPU_FILE = 'requirements-gpu.txt'

_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
logger = logging.getLogger(__name__)

_CACHE_LOCK = threading.Lock()
_ENV_CACHE: Dict[str, Any] = {}

_FFMPEG_LOCK = threading.Lock()
_FFMPEG_INSTALL: Dict[str, Any] = {
    'state': 'idle',       # idle / running / ok / error
    'stage': '',           # downloading / extracting / done / error
    'percent': 0,
    'downloaded_mb': 0.0,
    'total_mb': 0.0,
    'message': '',
}

_GPU_LOCK = threading.Lock()
_GPU_INSTALL: Dict[str, Any] = {
    'state': 'idle',       # idle / running / ok / error
    'message': '',
    'log_tail': [],
}

_BROWSER_LOCK = threading.Lock()
_BROWSER_INSTALL: Dict[str, Any] = {
    'state': 'idle',       # idle / running / ok / error
    'action': '',          # playwright / chromium
    'message': '',
    'log_tail': [],
}


def _parse_driver_major(version_str: str) -> Optional[float]:
    match = re.match(r'^(\d+(?:\.\d+)?)', str(version_str or '').strip())
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _has_nvidia_hardware_windows() -> bool:
    """无 nvidia-smi 时通过 Win32_VideoController 判断是否存在 NVIDIA 显卡硬件。"""
    if sys.platform != 'win32':
        return False
    try:
        proc = subprocess.run(
            [
                'powershell',
                '-NoProfile',
                '-Command',
                "(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name) -join '|'",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=_NO_WINDOW,
            check=False,
        )
        if proc.returncode != 0:
            return False
        names = (proc.stdout or b'').decode('utf-8', errors='replace')
        return 'nvidia' in names.lower()
    except Exception:
        return False


def _detect_gpu_packages() -> Tuple[Dict[str, str], List[str]]:
    installed: Dict[str, str] = {}
    missing: List[str] = []
    for pkg in GPU_PACKAGES:
        try:
            installed[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            missing.append(pkg)
        except Exception:
            missing.append(pkg)
    return installed, missing


def detect_gpu() -> Dict[str, Any]:
    """零显存占用检测 NVIDIA 显卡硬件、驱动版本与 GPU Python 依赖。"""
    installed, missing = _detect_gpu_packages()
    gpu_name = ''
    driver_version = ''
    smi_ok = False

    try:
        proc = subprocess.run(
            ['nvidia-smi', '--query-gpu=name,driver_version', '--format=csv,noheader'],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=_NO_WINDOW,
            check=False,
        )
        if proc.returncode == 0:
            lines = [
                line.strip()
                for line in (proc.stdout or b'').decode('utf-8', errors='replace').splitlines()
                if line.strip()
            ]
            if lines:
                parts = [p.strip() for p in lines[0].split(',', 1)]
                gpu_name = parts[0] if parts else ''
                driver_version = parts[1] if len(parts) > 1 else ''
                smi_ok = bool(gpu_name)
    except Exception:
        smi_ok = False

    has_req_file = os.path.isfile(REQUIREMENTS_GPU_FILE)
    is_frozen = bool(getattr(sys, 'frozen', False))

    if not smi_ok:
        if _has_nvidia_hardware_windows():
            status = 'driver_missing'
        else:
            status = 'no_gpu'
    else:
        driver_num = _parse_driver_major(driver_version)
        if driver_num is not None and driver_num < MIN_CUDA12_DRIVER:
            status = 'driver_outdated'
        elif missing:
            status = 'missing_deps'
        else:
            status = 'ready'

    return {
        'status': status,
        'gpu_name': gpu_name,
        'driver_version': driver_version,
        'installed_packages': installed,
        'missing_packages': missing,
        'driver_url': NVIDIA_DRIVER_URL,
        'can_install': (status == 'missing_deps' and has_req_file and not is_frozen),
    }


def detect_python() -> Dict[str, Any]:
    return {
        'version': platform.python_version(),
        'executable': sys.executable,
        'is_venv': sys.prefix != sys.base_prefix,
    }


def _find_playwright_chromium() -> bool:
    roots = []
    env_path = os.environ.get('PLAYWRIGHT_BROWSERS_PATH')
    if env_path and env_path != '0':
        roots.append(env_path)
    local_app_data = os.environ.get('LOCALAPPDATA')
    if local_app_data:
        roots.append(os.path.join(local_app_data, 'ms-playwright'))
    if sys.platform != 'win32':
        roots.append(os.path.expanduser('~/.cache/ms-playwright'))

    patterns = (
        'chromium-*/chrome-win*/chrome.exe',
        'chromium-*/chrome-linux/chrome',
        'chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium',
    )
    for root in roots:
        if not os.path.isdir(root):
            continue
        for pat in patterns:
            if glob.glob(os.path.join(root, pat)):
                return True
    return False


def _find_edge() -> bool:
    if sys.platform == 'win32':
        for path in (
            r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
            r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
        ):
            if os.path.isfile(path):
                return True
    return bool(shutil.which('msedge'))


def _find_chrome() -> bool:
    if sys.platform == 'win32':
        candidates = [
            r'C:\Program Files\Google\Chrome\Application\chrome.exe',
            r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        ]
        local_app_data = os.environ.get('LOCALAPPDATA')
        if local_app_data:
            candidates.append(os.path.join(local_app_data, 'Google', 'Chrome', 'Application', 'chrome.exe'))
        for path in candidates:
            if os.path.isfile(path):
                return True
    return bool(shutil.which('chrome') or shutil.which('google-chrome'))


def detect_browser() -> Dict[str, Any]:
    """按 browser_login.py 启动优先级纯文件检测 Playwright 与浏览器内核。"""
    is_frozen = bool(getattr(sys, 'frozen', False))
    pw_ok = importlib.util.find_spec('playwright') is not None
    if not pw_ok:
        return {
            'ready': False,
            'playwright_installed': False,
            'browser_name': '',
            'message': 'Playwright 未安装',
            'install_action': 'playwright',
            'can_install': not is_frozen,
        }
    if _find_playwright_chromium():
        return {
            'ready': True,
            'playwright_installed': True,
            'browser_name': 'Chromium (Playwright)',
            'message': 'Chromium (Playwright) 已就绪',
            'install_action': '',
            'can_install': False,
        }
    if _find_edge():
        return {
            'ready': True,
            'playwright_installed': True,
            'browser_name': 'Edge',
            'message': 'Edge 已就绪',
            'install_action': '',
            'can_install': False,
        }
    if _find_chrome():
        return {
            'ready': True,
            'playwright_installed': True,
            'browser_name': 'Chrome',
            'message': 'Chrome 已就绪',
            'install_action': '',
            'can_install': False,
        }
    return {
        'ready': False,
        'playwright_installed': True,
        'browser_name': '',
        'message': '未检测到 Chromium / Edge / Chrome',
        'install_action': 'chromium',
        'can_install': not is_frozen,
    }


def _disk_root(path: str) -> str:
    abs_path = os.path.abspath(path)
    drive, _ = os.path.splitdrive(abs_path)
    if drive:
        return drive.upper() + '\\'
    return os.path.sep


def _existing_parent(path: str) -> str:
    cur = os.path.abspath(path)
    while not os.path.exists(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return cur


def detect_disks(extra_paths: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """收集项目所在盘与已启用任务输出目录所在盘（去重），计算剩余与总空间。"""
    candidates = [os.getcwd()]
    if extra_paths:
        candidates.extend(p for p in extra_paths if p)

    seen = set()
    results: List[Dict[str, Any]] = []
    for path in candidates:
        try:
            root = _disk_root(path)
            if root in seen:
                continue
            seen.add(root)
            probe_target = root if os.path.exists(root) else _existing_parent(path)
            usage = shutil.disk_usage(probe_target)
            free_gb = round(usage.free / (1024 ** 3), 1)
            total_gb = round(usage.total / (1024 ** 3), 1)
            results.append({
                'drive': root,
                'free_gb': free_gb,
                'total_gb': total_gb,
                'low': free_gb < LOW_DISK_GB,
            })
        except OSError:
            continue
    return results


def get_ffmpeg_install_status() -> Dict[str, Any]:
    with _FFMPEG_LOCK:
        return dict(_FFMPEG_INSTALL)


def get_gpu_install_status() -> Dict[str, Any]:
    with _GPU_LOCK:
        snap = dict(_GPU_INSTALL)
        snap['log_tail'] = list(_GPU_INSTALL.get('log_tail') or [])
        return snap


def get_browser_install_status() -> Dict[str, Any]:
    with _BROWSER_LOCK:
        snap = dict(_BROWSER_INSTALL)
        snap['log_tail'] = list(_BROWSER_INSTALL.get('log_tail') or [])
        return snap


def get_env_status(
    refresh: bool = False,
    config_paths: Optional[Dict[str, Optional[str]]] = None,
    extra_disk_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """返回完整环境信息；FFmpeg / GPU / 浏览器探测结果默认缓存，refresh=True 强制重测。"""
    with _CACHE_LOCK:
        if refresh or not _ENV_CACHE:
            _ENV_CACHE['ffmpeg'] = detect_ffmpeg_tools(config_paths=config_paths)
            _ENV_CACHE['gpu'] = detect_gpu()
            _ENV_CACHE['browser'] = detect_browser()
            _ENV_CACHE['python'] = detect_python()
        ffmpeg_info = _ENV_CACHE['ffmpeg']
        gpu_info = _ENV_CACHE['gpu']
        browser_info = _ENV_CACHE['browser']
        python_info = _ENV_CACHE['python']

    return {
        'ffmpeg': ffmpeg_info,
        'ffmpeg_download_url': FFMPEG_DOWNLOAD_URL,
        'gpu': gpu_info,
        'python': python_info,
        'browser': browser_info,
        'disks': detect_disks(extra_paths=extra_disk_paths),
        'ffmpeg_install': get_ffmpeg_install_status(),
        'gpu_install': get_gpu_install_status(),
        'browser_install': get_browser_install_status(),
    }


def start_ffmpeg_install(config_paths: Optional[Dict[str, Optional[str]]] = None) -> Tuple[bool, str]:
    """后台线程流式下载并安装 FFmpeg / FFprobe。"""
    with _FFMPEG_LOCK:
        if _FFMPEG_INSTALL.get('state') == 'running':
            return False, '正在下载安装 FFmpeg，请稍候'
        _FFMPEG_INSTALL.update({
            'state': 'running',
            'stage': 'downloading',
            'percent': 0,
            'downloaded_mb': 0.0,
            'total_mb': 0.0,
            'message': '正在连接下载源…',
        })

    def _progress(info: Dict[str, Any]) -> None:
        downloaded = float(info.get('downloaded_bytes') or 0)
        total = float(info.get('total_bytes') or 0)
        stage = str(info.get('stage') or 'downloading')
        percent = int(info.get('percent') or 0)
        downloaded_mb = round(downloaded / (1024 * 1024), 1)
        total_mb = round(total / (1024 * 1024), 1) if total > 0 else 0.0
        if stage == 'extracting':
            msg = '下载完成，正在解压 ffmpeg.exe 与 ffprobe.exe…'
        elif total_mb > 0:
            msg = f'正在下载 {downloaded_mb:.1f} / {total_mb:.1f} MB ({percent}%)'
        else:
            msg = f'正在下载 {downloaded_mb:.1f} MB…'
        with _FFMPEG_LOCK:
            _FFMPEG_INSTALL.update({
                'state': 'running',
                'stage': stage,
                'percent': percent,
                'downloaded_mb': downloaded_mb,
                'total_mb': total_mb,
                'message': msg,
            })

    def _run() -> None:
        try:
            result = install_ffmpeg_windows(progress_cb=_progress)
            if config_paths:
                result = detect_ffmpeg_tools(config_paths=config_paths)
            with _CACHE_LOCK:
                _ENV_CACHE['ffmpeg'] = result
            with _FFMPEG_LOCK:
                _FFMPEG_INSTALL.update({
                    'state': 'ok',
                    'stage': 'done',
                    'percent': 100,
                    'message': 'FFmpeg 与 FFprobe 安装完成，已即刻生效',
                })
        except Exception as e:
            logger.exception('自动安装 FFmpeg 失败: %s', e)
            with _FFMPEG_LOCK:
                _FFMPEG_INSTALL.update({
                    'state': 'error',
                    'stage': 'error',
                    'message': f'安装失败: {e}',
                })

    threading.Thread(target=_run, daemon=True).start()
    return True, '已开始下载安装 FFmpeg'


def start_gpu_install() -> Tuple[bool, str]:
    """后台线程使用当前解释器执行 pip install -r requirements-gpu.txt。"""
    if getattr(sys, 'frozen', False):
        return False, '当前运行环境不支持在线安装 Python 依赖包'
    req_path = os.path.abspath(REQUIREMENTS_GPU_FILE)
    if not os.path.isfile(req_path):
        return False, f'未找到依赖清单 {REQUIREMENTS_GPU_FILE}'

    with _GPU_LOCK:
        if _GPU_INSTALL.get('state') == 'running':
            return False, '正在安装 GPU 渲染依赖，请稍候'
        _GPU_INSTALL.update({
            'state': 'running',
            'message': '正在执行 pip install -r requirements-gpu.txt…',
            'log_tail': [],
        })

    def _run() -> None:
        tail: deque[str] = deque(maxlen=8)
        cmd = [sys.executable, '-m', 'pip', 'install', '-r', req_path]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                creationflags=_NO_WINDOW,
            )
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                tail.append(line)
                with _GPU_LOCK:
                    _GPU_INSTALL['log_tail'] = list(tail)
                    _GPU_INSTALL['message'] = line[:120]
            rc = proc.wait()
            with _CACHE_LOCK:
                _ENV_CACHE['gpu'] = detect_gpu()
            with _GPU_LOCK:
                if rc == 0:
                    _GPU_INSTALL['state'] = 'ok'
                    _GPU_INSTALL['message'] = 'GPU 渲染依赖安装完成'
                else:
                    _GPU_INSTALL['state'] = 'error'
                    _GPU_INSTALL['message'] = f'安装失败（退出码 {rc}），请查看下方日志'
        except Exception as e:
            logger.exception('自动安装 GPU 依赖失败: %s', e)
            with _GPU_LOCK:
                _GPU_INSTALL['state'] = 'error'
                _GPU_INSTALL['message'] = f'安装失败: {e}'

    threading.Thread(target=_run, daemon=True).start()
    return True, '已开始安装 GPU 渲染依赖'


def start_browser_install() -> Tuple[bool, str]:
    """后台线程按当前缺失状态安装 Playwright 或下载 Chromium 内核。"""
    if getattr(sys, 'frozen', False):
        return False, '当前运行环境不支持在线安装浏览器依赖'

    br = detect_browser()
    if br.get('ready'):
        return False, '浏览器已就绪，无需重复安装'
    action = str(br.get('install_action') or '')
    if action == 'playwright':
        cmd = [sys.executable, '-m', 'pip', 'install', 'playwright']
        start_msg = '正在执行 pip install playwright…'
        ok_msg = 'Playwright 安装完成'
    elif action == 'chromium':
        cmd = [sys.executable, '-m', 'playwright', 'install', 'chromium']
        start_msg = '正在执行 playwright install chromium…'
        ok_msg = 'Chromium 下载安装完成'
    else:
        return False, '当前无需安装浏览器依赖'

    with _BROWSER_LOCK:
        if _BROWSER_INSTALL.get('state') == 'running':
            return False, '正在安装浏览器依赖，请稍候'
        _BROWSER_INSTALL.update({
            'state': 'running',
            'action': action,
            'message': start_msg,
            'log_tail': [],
        })

    def _run() -> None:
        tail: deque[str] = deque(maxlen=8)
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                creationflags=_NO_WINDOW,
            )
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                tail.append(line)
                with _BROWSER_LOCK:
                    _BROWSER_INSTALL['log_tail'] = list(tail)
                    _BROWSER_INSTALL['message'] = line[:120]
            rc = proc.wait()
            with _CACHE_LOCK:
                _ENV_CACHE['browser'] = detect_browser()
            with _BROWSER_LOCK:
                if rc == 0:
                    _BROWSER_INSTALL['state'] = 'ok'
                    _BROWSER_INSTALL['message'] = ok_msg
                else:
                    _BROWSER_INSTALL['state'] = 'error'
                    _BROWSER_INSTALL['message'] = f'安装失败（退出码 {rc}），请查看下方日志'
        except Exception as e:
            logger.exception('自动安装浏览器依赖失败: %s', e)
            with _BROWSER_LOCK:
                _BROWSER_INSTALL['state'] = 'error'
                _BROWSER_INSTALL['message'] = f'安装失败: {e}'

    threading.Thread(target=_run, daemon=True).start()
    return True, start_msg
