# -*- coding: utf-8 -*-
"""外部可执行工具（ffmpeg / ffprobe）探测、缓存与后台安装管理器。"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Callable, Dict, Optional

import requests

__all__ = (
    'FFMPEG_DOWNLOAD_URL',
    'FFMPEG_MISSING_MSG',
    'check_ffmpeg',
    'detect_ffmpeg_tools',
    'install_ffmpeg_windows',
    'is_ffmpeg_ready',
    'require_tool',
    'ToolsList',
)

FFMPEG_DOWNLOAD_URL = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'
FFMPEG_MISSING_MSG = '未检测到 FFmpeg/FFprobe，请先在 WebUI 右上角「⋮ → 环境」中一键下载安装'

_VERSION_RE = re.compile(r'version\s+([^\s]+)', re.IGNORECASE)
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
logger = logging.getLogger(__name__)


def _probe_binary_version(cmd: str) -> str:
    """运行 `<cmd> -version` 解析首行版本号，失败返回空字符串。"""
    try:
        proc = subprocess.run(
            [cmd, '-version'],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=5,
            creationflags=_NO_WINDOW,
            check=False,
        )
        if proc.returncode != 0:
            return ''
        first_line = (proc.stdout or b'').decode('utf-8', errors='replace').splitlines()
        if not first_line:
            return ''
        match = _VERSION_RE.search(first_line[0])
        if match:
            ver = match.group(1)
            # 去掉常见的构建后缀，保留干净的主版本号（如 7.1.1-essentials_build -> 7.1.1）
            return ver.split('-essentials')[0].split('-full')[0]
        return ''
    except Exception:
        return ''


def _is_usable_file(path: str) -> bool:
    return bool(path and os.path.isfile(path))


def _resolve_one_tool(
    name: str,
    configured: Optional[str] = None,
    tools_dir: str = 'tools',
) -> Dict[str, object]:
    """按 config -> tools/ -> PATH 顺序纯本地探测单个工具。"""
    exe_name = f'{name}.exe' if sys.platform == 'win32' else name

    # 1. 用户配置显式指定路径
    cfg_path = str(configured).strip() if configured else ''
    if cfg_path:
        if _is_usable_file(cfg_path):
            abs_path = os.path.abspath(cfg_path)
            return {
                'name': name,
                'ready': True,
                'path': abs_path,
                'version': _probe_binary_version(abs_path),
                'source': 'config',
            }
        which_cfg = shutil.which(cfg_path)
        if which_cfg:
            abs_path = os.path.abspath(which_cfg)
            return {
                'name': name,
                'ready': True,
                'path': abs_path,
                'version': _probe_binary_version(abs_path),
                'source': 'config',
            }

    # 2. 项目 tools/ 目录
    local_candidate = os.path.join(tools_dir, exe_name)
    if _is_usable_file(local_candidate):
        abs_path = os.path.abspath(local_candidate)
        return {
            'name': name,
            'ready': True,
            'path': abs_path,
            'version': _probe_binary_version(abs_path),
            'source': 'tools',
        }

    # 3. 系统 PATH
    found = shutil.which(name)
    if found:
        abs_path = os.path.abspath(found)
        return {
            'name': name,
            'ready': True,
            'path': abs_path,
            'version': _probe_binary_version(abs_path),
            'source': 'path',
        }

    return {
        'name': name,
        'ready': False,
        'path': '',
        'version': '',
        'source': 'missing',
    }


def detect_ffmpeg_tools(
    config_paths: Optional[Dict[str, Optional[str]]] = None,
    tools_dir: str = 'tools',
) -> Dict[str, object]:
    """纯本地探测 ffmpeg 与 ffprobe，并同步刷新 ToolsList 缓存。"""
    cfg = config_paths or {}
    ffmpeg_info = _resolve_one_tool('ffmpeg', cfg.get('ffmpeg'), tools_dir=tools_dir)
    ffprobe_info = _resolve_one_tool('ffprobe', cfg.get('ffprobe'), tools_dir=tools_dir)

    for info in (ffmpeg_info, ffprobe_info):
        name = str(info['name'])
        if info['ready'] and info['path']:
            ToolsList.set(name, str(info['path']))
        else:
            ToolsList._tools.pop(name, None)

    return {
        'ffmpeg': ffmpeg_info,
        'ffprobe': ffprobe_info,
        'ready': bool(ffmpeg_info['ready'] and ffprobe_info['ready']),
    }


def check_ffmpeg() -> bool:
    """无阻塞纯本地检测 ffmpeg / ffprobe 是否同时就绪。"""
    return bool(detect_ffmpeg_tools()['ready'])


def is_ffmpeg_ready() -> bool:
    """轻量判断 ffmpeg / ffprobe 是否均已就绪（供导航红点与横幅使用）。"""
    if not ToolsList._tools.get('ffmpeg') or not ToolsList._tools.get('ffprobe'):
        # 尚未检测过或此前缺失时，做一次轻量本地文件/PATH检查（不重复跑 -version）
        exe_ext = '.exe' if sys.platform == 'win32' else ''
        for name in ('ffmpeg', 'ffprobe'):
            cached = ToolsList._tools.get(name)
            if cached and _is_usable_file(cached):
                continue
            local = os.path.join('tools', f'{name}{exe_ext}')
            found = local if _is_usable_file(local) else shutil.which(name)
            if found:
                ToolsList.set(name, os.path.abspath(found))
            else:
                return False
    return bool(ToolsList._tools.get('ffmpeg') and ToolsList._tools.get('ffprobe'))


def require_tool(name: str) -> str:
    """获取必须存在的工具路径；缺失时抛出明确中文提示而非 NoneType 异常。"""
    path = ToolsList.get(name, auto_install=False)
    if not path:
        raise RuntimeError(FFMPEG_MISSING_MSG)
    return path


def install_ffmpeg_windows(
    progress_cb: Optional[Callable[[Dict[str, object]], None]] = None,
    tools_dir: str = 'tools',
    download_url: str = FFMPEG_DOWNLOAD_URL,
) -> Dict[str, object]:
    """在 Windows 下流式下载并解压 ffmpeg.exe 与 ffprobe.exe（不保留 ffplay.exe）。"""
    if sys.platform != 'win32':
        raise RuntimeError('当前系统不支持自动下载 FFmpeg，请使用系统包管理器安装后点击重新检测')

    os.makedirs(tools_dir, exist_ok=True)
    part_path = os.path.join(tools_dir, 'ffmpeg-release-essentials.zip.part')
    extract_tmp_files: list[str] = []

    def _emit(payload: Dict[str, object]) -> None:
        if progress_cb:
            try:
                progress_cb(payload)
            except Exception:
                pass

    try:
        logger.info('开始下载 FFmpeg: %s', download_url)
        with requests.get(download_url, stream=True, timeout=(15, 60)) as resp:
            resp.raise_for_status()
            total_bytes = int(resp.headers.get('Content-Length') or 0)
            downloaded = 0
            last_emit_bytes = 0
            _emit({
                'stage': 'downloading',
                'downloaded_bytes': 0,
                'total_bytes': total_bytes,
                'percent': 0,
            })
            with open(part_path, 'wb') as out:
                for chunk in resp.iter_content(chunk_size=1024 * 64):
                    if not chunk:
                        continue
                    out.write(chunk)
                    downloaded += len(chunk)
                    if downloaded - last_emit_bytes >= 256 * 1024 or (total_bytes and downloaded >= total_bytes):
                        last_emit_bytes = downloaded
                        percent = int(min(100, downloaded * 100 / total_bytes)) if total_bytes > 0 else 0
                        _emit({
                            'stage': 'downloading',
                            'downloaded_bytes': downloaded,
                            'total_bytes': total_bytes,
                            'percent': percent,
                        })

        _emit({
            'stage': 'extracting',
            'downloaded_bytes': downloaded,
            'total_bytes': total_bytes or downloaded,
            'percent': 100,
        })

        targets = {
            '/bin/ffmpeg.exe': 'ffmpeg.exe',
            '/bin/ffprobe.exe': 'ffprobe.exe',
        }
        extracted: Dict[str, str] = {}
        try:
            zf = zipfile.ZipFile(part_path, 'r')
        except zipfile.BadZipFile as e:
            raise RuntimeError('下载的 FFmpeg 压缩包已损坏，请检查网络后重试') from e

        with zf:
            for member in zf.namelist():
                norm_member = member.replace('\\', '/')
                for suffix, out_name in targets.items():
                    if norm_member.endswith(suffix) and out_name not in extracted:
                        fd, tmp_file = tempfile.mkstemp(prefix=f'.{out_name}.', suffix='.tmp', dir=tools_dir)
                        extract_tmp_files.append(tmp_file)
                        with os.fdopen(fd, 'wb') as dst, zf.open(member, 'r') as src:
                            shutil.copyfileobj(src, dst)
                        extracted[out_name] = tmp_file

        missing = [name for name in ('ffmpeg.exe', 'ffprobe.exe') if name not in extracted]
        if missing:
            raise RuntimeError(f'压缩包内缺少必要文件: {", ".join(missing)}')

        for out_name, tmp_file in extracted.items():
            final_path = os.path.join(tools_dir, out_name)
            os.replace(tmp_file, final_path)
            if tmp_file in extract_tmp_files:
                extract_tmp_files.remove(tmp_file)

        logger.info('FFmpeg 与 FFprobe 已安装到 %s', os.path.abspath(tools_dir))
    finally:
        for tmp_file in extract_tmp_files:
            try:
                if os.path.exists(tmp_file):
                    os.remove(tmp_file)
            except OSError:
                pass
        try:
            if os.path.exists(part_path):
                os.remove(part_path)
        except OSError:
            pass

    return detect_ffmpeg_tools(tools_dir=tools_dir)


class ToolsList(dict):
    _tools: Dict[str, str] = {}

    @classmethod
    def get(cls, name: str, auto_install: bool = False) -> Optional[str]:
        del auto_install  # 历史参数保留签名兼容，主流程不再触发命令行阻塞安装
        if not cls._tools.get(name) and name in ('ffmpeg', 'ffprobe'):
            detect_ffmpeg_tools()
        return cls._tools.get(name)

    @classmethod
    def set(cls, name: str, path: str) -> None:
        cls._tools[name] = path
