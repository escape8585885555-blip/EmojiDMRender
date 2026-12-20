import json
import logging
import subprocess
import os
from typing import Tuple
from .toolsmgr import ToolsList

__all__ = ['bili_islogin', 'bili_login', 'bili_check_login']

logger = logging.getLogger(__name__)

_NETWORK_ERROR_KEYWORDS = (
    'connection',
    'reset',
    'timed out',
    'timeout',
    'eof',
    'dns',
    'ssl',
    'tls',
    'os error 10054',
    '10054',
    '10053',
    '10060',
    'reqwest',
    'hyper',
    'network',
    'broken pipe',
    'failed to lookup',
    'temporarily unavailable',
    'proxy',
    'remote end closed',
)


def _has_valid_local_cookie(cookies_path: str) -> bool:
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
    has_bili_jct = any(isinstance(item, dict) and item.get('name') == 'bili_jct' and item.get('value') for item in cookie_list)
    return bool(has_bili_jct and token_info.get('access_token') and token_info.get('refresh_token'))


def bili_check_login(cookies_path: str, timeout: int = 30) -> Tuple[str, str]:
    """检查并尝试续期 B 站登录态。

    返回 (status, detail):
    - 'ok': 续期/校验成功
    - 'network_error': 网络异常或超时（不应误判为 Cookie 失效）
    - 'auth_error': Cookie 文件缺失/损坏或明确鉴权失效
    """
    if not _has_valid_local_cookie(cookies_path):
        return 'auth_error', 'Cookie 文件不存在或格式损坏'

    renew_args = [ToolsList.get('biliup'), '-u', cookies_path, 'renew']
    try:
        proc = subprocess.Popen(
            renew_args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    except Exception as e:
        return 'network_error', str(e)

    try:
        out_bytes, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return 'network_error', f'biliup renew 超时 ({timeout}s)'

    out = (out_bytes or b'').decode('utf-8', errors='replace')
    out_lower = out.lower()
    if proc.returncode == 0 and 'error' not in out_lower:
        return 'ok', out.strip()
    if any(kw in out_lower for kw in _NETWORK_ERROR_KEYWORDS):
        return 'network_error', out.strip()
    return 'auth_error', out.strip() or f'returncode={proc.returncode}'


def bili_islogin(cookies_path: str, timeout: int = 30, **kwargs) -> bool:
    status, _ = bili_check_login(cookies_path, timeout=timeout)
    return status == 'ok'


def bili_login(cookies: str, account: str = None, interactive: bool = False, timeout: int = 30, **kwargs):
    if not (cookies or account):
        raise ValueError('cookies or account must be set.')
    if cookies is None:
        account = account
        cookies = f'.login_info/{account}.json'
    else:
        account = os.path.basename(cookies).split('.')[0]
        cookies = cookies

    os.makedirs(os.path.dirname(cookies) or '.', exist_ok=True)
    status, detail = bili_check_login(cookies, timeout=timeout)
    if status == 'ok':
        return cookies
    if status == 'network_error' and _has_valid_local_cookie(cookies):
        logger.warning(f'B站账号 {account} 续期检查网络异常（{detail}），沿用本地 Cookie 继续上传')
        return cookies
    if not interactive:
        raise RuntimeError(f'B站账号 {account} 登录态失效或缺少 Cookie（{detail}），请前往 WebUI「Cookie 管理」重新登录')

    login_args = [ToolsList.get('biliup'), '-u', cookies, 'login']
    while not bili_islogin(cookies, timeout=timeout):
        print(f'正在登录名称为 {account} 的B站账户:')
        proc = subprocess.Popen(login_args)
        proc.wait()
    # print(f'将 {account} 的登录信息保存到 {cookies}.')
    return cookies
    