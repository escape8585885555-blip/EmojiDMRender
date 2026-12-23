# -*- coding: utf-8 -*-
"""
bili_auth.py
B站 TV 端 OAuth2 扫码登录与 Token 续期（纯 Python 实现，替代 biliup.exe）。

保存的 JSON 结构与 biliup-rs 保持 100% 一致（cookie_info / sso / token_info / platform: "BiliTV"），
现有 `.login_info/b站_*.json` 无需重新登录即可直接续期和投稿。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests
import segno

TV_APPKEY = '4409e2ce8ffd12b8'
TV_APPSEC = '59b43e04ad6965f34319062b478f83dd'

AUTH_CODE_URL = 'https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code'
POLL_URL = 'https://passport.bilibili.com/x/passport-tv-login/qrcode/poll'
REFRESH_TOKEN_URL = 'https://passport.bilibili.com/api/v2/oauth2/refresh_token'

HEADERS = {
    'User-Agent': 'Mozilla/5.0 BiliDroid/6.73.1 (bbcallen@gmail.com)',
    'Content-Type': 'application/x-www-form-urlencoded',
}


def sign_params(params: Dict[str, Any]) -> Dict[str, str]:
    """按 key 字典序排序并拼接 TV_APPSEC 计算 MD5 签名，返回带 sign 的新字典。"""
    signed = {str(k): str(v) for k, v in sorted(params.items())}
    query = urlencode(signed)
    digest = hashlib.md5(f'{query}{TV_APPSEC}'.encode('utf-8')).hexdigest()
    signed['sign'] = digest
    return signed


def make_qr_data_uri(url: str) -> str:
    """将登录链接编码为离线 SVG data URI，供 WebUI 直接展示。"""
    return segno.make(url).svg_data_uri(
        scale=6,
        border=2,
        dark='#000000',
        light='#FFFFFF',
    )


def request_qrcode(timeout: int = 15) -> Tuple[str, str]:
    """申请 B站 TV 端登录二维码，返回 (qr_url, auth_code)。"""
    payload = sign_params({
        'appkey': TV_APPKEY,
        'local_id': '0',
        'ts': str(int(time.time())),
    })
    resp = requests.post(AUTH_CODE_URL, data=payload, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    try:
        body = resp.json()
    except ValueError as e:
        raise RuntimeError(f'B站二维码接口返回非 JSON 数据: {e}') from e

    code = body.get('code')
    data = body.get('data') or {}
    if code != 0:
        msg = body.get('message') or body.get('msg') or ''
        raise RuntimeError(f'获取B站登录二维码失败 (code={code}): {msg}')

    qr_url = str(data.get('url') or '').strip()
    auth_code = str(data.get('auth_code') or '').strip()
    if not qr_url or not auth_code:
        raise RuntimeError('B站二维码接口返回缺少 url 或 auth_code')
    return qr_url, auth_code


def _normalize_auth_payload(
    data: Dict[str, Any],
    fallback_sso: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """将扫码/续期接口返回的数据规范化为 BiliTV 登录态结构。"""
    if not isinstance(data, dict):
        raise RuntimeError('B站认证返回数据格式异常')

    raw_cookie_info = data.get('cookie_info')
    if not isinstance(raw_cookie_info, dict):
        raise RuntimeError('B站认证返回缺少 cookie_info')

    raw_cookies = raw_cookie_info.get('cookies')
    if not isinstance(raw_cookies, list) or not raw_cookies:
        raise RuntimeError('B站认证返回缺少 cookie_info.cookies')

    has_bili_jct = any(
        isinstance(item, dict) and item.get('name') == 'bili_jct' and item.get('value')
        for item in raw_cookies
    )
    if not has_bili_jct:
        raise RuntimeError('B站认证返回缺少 bili_jct Cookie')

    domains = raw_cookie_info.get('domains')
    cookie_info: Dict[str, Any] = {
        'cookies': raw_cookies,
        'domains': domains if isinstance(domains, list) else [],
    }

    raw_token_info = data.get('token_info')
    if isinstance(raw_token_info, dict):
        token_src = raw_token_info
    else:
        token_src = data

    access_token = str(token_src.get('access_token') or '').strip()
    refresh_token = str(token_src.get('refresh_token') or '').strip()
    if not access_token or not refresh_token:
        raise RuntimeError('B站认证返回缺少 access_token 或 refresh_token')

    token_info: Dict[str, Any] = {
        'mid': token_src.get('mid'),
        'access_token': access_token,
        'refresh_token': refresh_token,
        'expires_in': token_src.get('expires_in'),
    }

    sso = data.get('sso')
    if not isinstance(sso, list):
        sso = list(fallback_sso) if isinstance(fallback_sso, list) else []

    return {
        'cookie_info': cookie_info,
        'sso': sso,
        'token_info': token_info,
        'platform': 'BiliTV',
    }


def poll_qrcode(auth_code: str, timeout: int = 15) -> Tuple[str, Dict[str, Any] | str]:
    """轮询 B站 TV 端二维码扫码状态。

    返回 (status, payload_or_message):
    - ('ok', normalized_payload)
    - ('waiting', message)
    - ('scanned', message)
    - ('expired', message)
    - ('error', message)
    """
    payload = sign_params({
        'appkey': TV_APPKEY,
        'auth_code': auth_code,
        'local_id': '0',
        'ts': str(int(time.time())),
    })
    resp = requests.post(POLL_URL, data=payload, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    try:
        body = resp.json()
    except ValueError as e:
        return 'error', f'轮询返回非 JSON 数据: {e}'

    code = body.get('code')
    if code == 0:
        try:
            normalized = _normalize_auth_payload(body.get('data') or {})
        except RuntimeError as e:
            return 'error', str(e)
        return 'ok', normalized
    if code == 86039:
        return 'waiting', '请使用 B站手机 App 扫描下方二维码登录'
    if code == 86090:
        return 'scanned', '已扫码，请在 B站手机 App 上点击确认登录'
    if code == 86038:
        return 'expired', '二维码已过期，请重新点击开始登录'

    msg = body.get('message') or body.get('msg') or ''
    return 'error', f'扫码登录失败 (code={code}): {msg}'


def save_bili_cookie(path: str | Path, payload: Dict[str, Any]) -> Path:
    """原子写入 B站 Cookie JSON 文件（临时文件 + os.replace）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f'.{target.name}.',
        suffix='.tmp',
        dir=str(target.parent),
    )
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def has_valid_local_cookie(cookies_path: str | Path) -> bool:
    """检查本地 B站 Cookie 文件是否存在且包含必要凭据字段。"""
    if not cookies_path or not os.path.isfile(cookies_path):
        return False
    try:
        with open(cookies_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    cookie_list = (data.get('cookie_info') or {}).get('cookies')
    token_info = data.get('token_info') or {}
    if not isinstance(cookie_list, list) or not cookie_list:
        return False
    has_bili_jct = any(
        isinstance(item, dict) and item.get('name') == 'bili_jct' and item.get('value')
        for item in cookie_list
    )
    return bool(has_bili_jct and token_info.get('access_token') and token_info.get('refresh_token'))


def refresh_cookie(cookies_path: str | Path, timeout: int = 30) -> Tuple[str, str]:
    """使用 refresh_token 续期本地 B站 Cookie 文件并原子写回。

    返回 (status, detail):
    - ('ok', '续期成功')
    - ('network_error', detail)
    - ('auth_error', detail)
    """
    if not has_valid_local_cookie(cookies_path):
        return 'auth_error', 'Cookie 文件不存在或格式损坏'

    try:
        with open(cookies_path, 'r', encoding='utf-8') as f:
            local_data = json.load(f)
    except Exception as e:
        return 'auth_error', f'读取 Cookie 文件失败: {e}'

    token_info = local_data.get('token_info') or {}
    access_token = str(token_info.get('access_token') or '').strip()
    refresh_token = str(token_info.get('refresh_token') or '').strip()
    fallback_sso = local_data.get('sso') if isinstance(local_data.get('sso'), list) else []

    payload = sign_params({
        'access_key': access_token,
        'actionKey': 'appkey',
        'appkey': TV_APPKEY,
        'refresh_token': refresh_token,
        'ts': str(int(time.time())),
    })
    try:
        resp = requests.post(REFRESH_TOKEN_URL, data=payload, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
    except requests.RequestException as e:
        return 'network_error', str(e)

    try:
        body = resp.json()
    except ValueError as e:
        return 'network_error', f'续期接口返回非 JSON 数据: {e}'

    code = body.get('code')
    if code == 0:
        try:
            normalized = _normalize_auth_payload(body.get('data') or {}, fallback_sso=fallback_sso)
            save_bili_cookie(cookies_path, normalized)
        except Exception as e:
            return 'auth_error', f'保存续期后的 Cookie 失败: {e}'
        return 'ok', '续期成功'

    msg = body.get('message') or body.get('msg') or ''
    return 'auth_error', f'code={code}: {msg}' if msg else f'code={code}'
