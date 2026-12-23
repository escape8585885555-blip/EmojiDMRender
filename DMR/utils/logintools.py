import logging
import os
from typing import Tuple

from DMR.Login.bili_auth import has_valid_local_cookie, refresh_cookie

__all__ = ['bili_islogin', 'bili_login', 'bili_check_login']

logger = logging.getLogger(__name__)


def _has_valid_local_cookie(cookies_path: str) -> bool:
    return has_valid_local_cookie(cookies_path)


def bili_check_login(cookies_path: str, timeout: int = 30) -> Tuple[str, str]:
    """检查并尝试续期 B 站登录态。

    返回 (status, detail):
    - 'ok': 续期/校验成功
    - 'network_error': 网络异常或超时（不应误判为 Cookie 失效）
    - 'auth_error': Cookie 文件缺失/损坏或明确鉴权失效
    """
    return refresh_cookie(cookies_path, timeout=timeout)


def bili_islogin(cookies_path: str, timeout: int = 30, **kwargs) -> bool:
    status, _ = bili_check_login(cookies_path, timeout=timeout)
    return status == 'ok'


def bili_login(cookies: str, account: str = None, timeout: int = 30, **kwargs):
    if not (cookies or account):
        raise ValueError('cookies or account must be set.')
    if cookies is None:
        cookies = f'.login_info/{account}.json'
    else:
        account = os.path.basename(cookies).split('.')[0]

    os.makedirs(os.path.dirname(cookies) or '.', exist_ok=True)
    status, detail = bili_check_login(cookies, timeout=timeout)
    if status == 'ok':
        return cookies
    if status == 'network_error' and has_valid_local_cookie(cookies):
        logger.warning(f'B站账号 {account} 续期检查网络异常（{detail}），沿用本地 Cookie 继续上传')
        return cookies
    raise RuntimeError(
        f'B站账号 {account} 登录态失效或缺少 Cookie（{detail}），请前往 WebUI「Cookie 管理」重新登录'
    )
