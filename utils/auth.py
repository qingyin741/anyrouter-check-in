"""新版网页刷新认证。只持久化刷新 Cookie，不保存短期访问令牌。"""

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx

REFRESH_COOKIE = 'new_api_refresh'
REFRESH_COOKIE_PATH = '/api/user/auth'


class AuthenticationError(Exception):
	"""可安全显示的认证错误，不包含服务端正文或凭据。"""


def install_cookies(client: httpx.Client, cookies: dict, domain: str) -> None:
	"""保留新版刷新 Cookie 的路径限制，避免发送到签到/模型接口。"""
	host = urlsplit(domain).hostname
	if not host:
		raise AuthenticationError('无效的服务商域名')
	for name, value in cookies.items():
		client.cookies.set(name, value, domain=host, path=REFRESH_COOKIE_PATH if name == REFRESH_COOKIE else '/')


def refresh_access_token(client: httpx.Client, url: str) -> str:
	"""只刷新一次，明确失败后停止；绝不以旧 session 自动降级。"""
	try:
		response = client.post(url, headers={'Accept': 'application/json'}, timeout=30)
	except httpx.RequestError as exc:
		raise AuthenticationError('刷新登录态请求失败，请检查网络后重试') from exc
	# Domain 属性带点时 CookieJar 会保留两个同名 Cookie，统一到当前主机。
	host = urlsplit(url).hostname
	for cookie in response.cookies.jar:
		if cookie.name == REFRESH_COOKIE and cookie.domain.lstrip('.') == host and cookie.path == REFRESH_COOKIE_PATH:
			for old in list(client.cookies.jar):
				if old.name == REFRESH_COOKIE and old.domain.lstrip('.') == host:
					client.cookies.jar.clear(old.domain, old.path, old.name)
			if host and cookie.value is not None:
				client.cookies.set(REFRESH_COOKIE, cookie.value, domain=host, path=REFRESH_COOKIE_PATH)
	if response.status_code in (401, 403):
		raise AuthenticationError(f'刷新登录态 HTTP {response.status_code}：请重新登录并更新 new_api_refresh')
	if response.status_code != 200:
		raise AuthenticationError(f'刷新登录态 HTTP {response.status_code}，未发送签到请求')
	mime = response.headers.get('Content-Type', '').partition(';')[0].strip().lower()
	if mime != 'application/json' and not mime.endswith('+json'):
		raise AuthenticationError('刷新接口未返回 JSON，请检查 WAF 或服务商地址')
	try:
		payload = response.json()
	except ValueError as exc:
		raise AuthenticationError('刷新接口返回无效 JSON') from exc
	data = payload.get('data') if isinstance(payload, dict) else None
	token = data.get('access_token') if isinstance(data, dict) else None
	if (
		not isinstance(payload, dict)
		or payload.get('success') is not True
		or not isinstance(token, str)
		or not token.strip()
	):
		raise AuthenticationError('刷新接口未返回有效 access_token，请重新登录')
	if any(char.isspace() for char in token):
		raise AuthenticationError('刷新接口返回的 access_token 格式无效')
	return token


@contextmanager
def refresh_cookie_state(client: httpx.Client, domain: str, configured_cookies: dict):
	"""按原始凭据隔离缓存；锁覆盖刷新和签到，轮换后立即落盘。"""
	host = urlsplit(domain).hostname
	if not host:
		raise AuthenticationError('无效的服务商域名')
	identity = json.dumps([domain.rstrip('/'), configured_cookies], sort_keys=True, separators=(',', ':'))
	key = hashlib.sha256(identity.encode()).hexdigest()
	state_dir = Path(os.getenv('CHECKIN_AUTH_STATE_DIR', '.auth_state'))
	state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
	state_path = state_dir / f'{key}.json'
	lock_path = state_dir / f'{key}.lock'
	try:
		lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
	except FileExistsError as exc:
		raise AuthenticationError(
			'该账号正在运行；若上次被强制终止，请确认无进程后移除 .auth_state 中的锁文件'
		) from exc
	os.close(lock_fd)
	try:
		if state_path.exists():
			try:
				state = json.loads(state_path.read_text())
				if not isinstance(state, dict):
					raise ValueError('invalid state')
				value = state['refresh_cookie']
				if state.get('version') != 1 or not isinstance(value, str) or not value:
					raise ValueError('invalid state')
				client.cookies.set(REFRESH_COOKIE, value, domain=host, path=REFRESH_COOKIE_PATH)
			except (ValueError, KeyError, TypeError) as exc:
				raise AuthenticationError('刷新 Cookie 缓存损坏，请重新导入登录凭据') from exc

		def save():
			value = client.cookies.get(REFRESH_COOKIE, domain=host, path=REFRESH_COOKIE_PATH)
			if not value:
				state_path.unlink(missing_ok=True)
				return
			temp_path = state_path.with_suffix('.tmp')
			fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
			with os.fdopen(fd, 'w') as stream:
				json.dump({'version': 1, 'refresh_cookie': value}, stream)
			os.chmod(temp_path, 0o600)
			os.replace(temp_path, state_path)

		try:
			yield save
		finally:
			save()
	finally:
		lock_path.unlink(missing_ok=True)
