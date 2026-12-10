import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

import checkin
from utils.auth import AuthenticationError, install_cookies, refresh_access_token, refresh_cookie_state
from utils.browser import has_session_cookie, is_logged_in
from utils.config import AccountConfig, AppConfig, load_accounts_config

DOMAIN = 'https://anyrouter.top'


def test_refresh_account_requires_no_api_user(monkeypatch):
	monkeypatch.setenv('ANYROUTER_ACCOUNTS', json.dumps([{'cookies': {'new_api_refresh': 'initial'}}]))
	accounts = load_accounts_config()
	assert accounts is not None
	account = accounts[0]
	assert account.api_user is None
	assert account.auth_mode == 'auto'
	monkeypatch.setenv('ANYROUTER_ACCOUNTS', '[{"cookies":{"session":"old"},"auth_mode":"session"}]')
	assert load_accounts_config() is None
	monkeypatch.setenv('ANYROUTER_ACCOUNTS', '[{"cookies":{"session":"old"}}]')
	assert load_accounts_config() is None
	monkeypatch.setenv('ANYROUTER_ACCOUNTS', '[{"cookies":"new_api_refresh=initial"}]')
	accounts = load_accounts_config()
	assert accounts is not None and accounts[0].api_user is None


@pytest.mark.parametrize('mode', ['wrong', None, 3])
def test_invalid_auth_mode_is_rejected(monkeypatch, mode):
	monkeypatch.setenv(
		'ANYROUTER_ACCOUNTS', json.dumps([{'cookies': {'new_api_refresh': 'initial'}, 'auth_mode': mode}])
	)
	assert load_accounts_config() is None


def test_refresh_rotation_survives_two_full_runs(monkeypatch, tmp_path, capsys):
	monkeypatch.setenv('CHECKIN_AUTH_STATE_DIR', str(tmp_path))
	monkeypatch.delenv('PROVIDERS', raising=False)
	monkeypatch.delenv('CHECKIN_PROXY_URL', raising=False)
	provider = AppConfig.load_from_env().providers['anyrouter']
	account = AccountConfig(cookies={'new_api_refresh': 'initial'}, api_user='stale', auth_mode='refresh')
	assert isinstance(account.cookies, dict)
	seen = []
	refresh_values = iter(['initial', 'rotated-1'])
	rotation = iter(['rotated-1', 'rotated-2'])

	def respond(request):
		seen.append((request.method, request.url.path))
		if request.url.path == '/api/user/auth/refresh':
			assert request.method == 'POST'
			assert request.content == b''
			assert request.headers['Cookie'] == f'new_api_refresh={next(refresh_values)}'
			assert 'Authorization' not in request.headers
			return httpx.Response(
				200,
				json={'success': True, 'data': {'access_token': 'temporary-bearer'}},
				headers={
					'Set-Cookie': f'new_api_refresh={next(rotation)}; Domain=anyrouter.top; Path=/api/user/auth; HttpOnly; Secure',
				},
			)
		assert 'new_api_refresh' not in request.headers.get('Cookie', '')
		assert request.headers['Authorization'] == 'Bearer temporary-bearer'
		assert 'New-Api-User' not in request.headers
		if request.url.path == '/api/user/self':
			return httpx.Response(200, json={'success': True, 'data': {'quota': 0, 'used_quota': 0}})
		return httpx.Response(
			200, json={'success': True, 'data': {'enabled': True, 'stats': {'checked_in_today': True}}}
		)

	real_client = httpx.Client
	monkeypatch.setattr(checkin.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(respond)))
	for _ in range(2):
		success, _, after = checkin.run_check_in_requests(account.cookies, account, 'modern', provider)
		assert success
		assert after is not None
		assert after['new_api_checkin'].state == 'already_checked'
	assert seen == [('POST', '/api/user/auth/refresh'), ('GET', '/api/user/self'), ('GET', '/api/user/checkin')] * 2
	state = list(tmp_path.glob('*.json'))
	assert len(state) == 1
	assert state[0].stat().st_mode & 0o777 == 0o600
	assert json.loads(state[0].read_text())['refresh_cookie'] == 'rotated-2'
	assert 'temporary-bearer' not in state[0].read_text()
	assert not list(tmp_path.glob('*.lock'))
	assert 'rotated' not in capsys.readouterr().out


@pytest.mark.parametrize(
	'response',
	[
		httpx.Response(401),
		httpx.Response(403),
		httpx.Response(429),
		httpx.Response(302, headers={'Location': 'https://other.example/'}),
		httpx.Response(200, text='<html>private response</html>', headers={'Content-Type': 'text/html'}),
		httpx.Response(200, content=b'{', headers={'Content-Type': 'application/json'}),
		httpx.Response(200, json={'success': False, 'data': {'access_token': 'bad'}}),
		httpx.Response(200, json={'success': True, 'data': {'access_token': 'invalid\r\nheader'}}),
		httpx.Response(200, json={'success': True, 'data': {}}),
	],
)
def test_refresh_failure_never_submits(monkeypatch, tmp_path, response, capsys):
	monkeypatch.setenv('CHECKIN_AUTH_STATE_DIR', str(tmp_path))
	requests = []

	def respond(request):
		requests.append(request.url.path)
		return response

	real_client = httpx.Client
	monkeypatch.setattr(checkin.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(respond)))
	account = AccountConfig(cookies={'new_api_refresh': 'initial'})
	assert isinstance(account.cookies, dict)
	provider = AppConfig.load_from_env().providers['anyrouter']
	assert checkin.run_check_in_requests(account.cookies, account, 'test', provider)[0] is False
	assert requests == ['/api/user/auth/refresh']
	assert 'private response' not in capsys.readouterr().out
	assert not list(tmp_path.glob('*.lock'))


def test_missing_refresh_cookie_explains_marker_is_not_credential(monkeypatch, capsys):
	account = AccountConfig(cookies={'new_api_has_session': '1'})
	assert isinstance(account.cookies, dict)
	provider = AppConfig.load_from_env().providers['anyrouter']
	assert checkin.run_check_in_requests(account.cookies, account, 'test', provider)[0] is False
	assert 'new_api_has_session 只是登录标记' in capsys.readouterr().out


def test_rotation_saved_even_when_refresh_payload_is_invalid(monkeypatch, tmp_path):
	monkeypatch.setenv('CHECKIN_AUTH_STATE_DIR', str(tmp_path))
	with httpx.Client(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(
				200,
				json={},
				headers={
					'Set-Cookie': 'new_api_refresh=recovered; Path=/api/user/auth',
				},
			)
		)
	) as client:
		install_cookies(client, {'new_api_refresh': 'initial'}, DOMAIN)
		with pytest.raises(AuthenticationError), refresh_cookie_state(client, DOMAIN, {'new_api_refresh': 'initial'}):
			refresh_access_token(client, DOMAIN + '/api/user/auth/refresh')
	assert json.loads(next(tmp_path.glob('*.json')).read_text())['refresh_cookie'] == 'recovered'


def test_state_isolated_when_credentials_change_and_prevents_concurrent_rotation(monkeypatch, tmp_path):
	monkeypatch.setenv('CHECKIN_AUTH_STATE_DIR', str(tmp_path))
	with httpx.Client() as client:
		install_cookies(client, {'new_api_refresh': 'a'}, DOMAIN)
		with refresh_cookie_state(client, DOMAIN, {'new_api_refresh': 'a'}):
			with (
				pytest.raises(AuthenticationError, match='正在运行'),
				refresh_cookie_state(client, DOMAIN, {'new_api_refresh': 'a'}),
			):
				pass
		with refresh_cookie_state(client, DOMAIN, {'new_api_refresh': 'b'}):
			pass
	assert len(list(tmp_path.glob('*.json'))) == 2


@pytest.mark.asyncio
async def test_browser_recognizes_refresh_cookie_and_modern_route():
	async def cookies():
		return [{'name': 'new_api_refresh', 'value': 'browser-cookie'}]

	page: Any = SimpleNamespace(context=SimpleNamespace(cookies=cookies), url=DOMAIN + '/profile')
	assert await has_session_cookie(page)
	assert await is_logged_in(page)


def test_browser_password_login_passes_captured_bearer_without_refresh(monkeypatch):
	from utils.browser import BrowserLoginResult

	async def fake_login(*args):
		return BrowserLoginResult(cookies={'new_api_refresh': 'browser-cookie'}, api_user='123', token='browser-bearer')

	def fake_requests(cookies, account, name, provider, **kwargs):
		assert kwargs['token'] == 'browser-bearer'
		return True, None, None

	monkeypatch.setattr(checkin, 'login_with_credentials', fake_login)
	monkeypatch.setattr(checkin, 'run_check_in_requests', fake_requests)
	account = AccountConfig(cookies=None, email='test@example.com', password='test')
	assert asyncio.run(checkin.check_in_account(account, 0, AppConfig.load_from_env()))[0]


@pytest.mark.asyncio
async def test_browser_login_captures_only_same_origin_auth_response(monkeypatch, tmp_path):
	monkeypatch.setenv('CHECKIN_BROWSER_PROFILE_DIR', str(tmp_path))
	listeners: dict[str, Any] = {}

	async def emit(url, payload):
		async def json_body():
			return payload

		await listeners['response'](SimpleNamespace(url=url, status=200, json=json_body))

	class Page:
		url = DOMAIN + '/profile'

		def on(self, event, callback):
			listeners[event] = callback

		def remove_listener(self, event, callback):
			assert listeners.pop(event) == callback

	class Context:
		async def new_page(self):
			return Page()

		async def cookies(self):
			return [{'name': 'new_api_refresh', 'value': 'browser-cookie'}]

		async def close(self):
			pass

	async def launch(*args, **kwargs):
		return Context()

	async def prepare(*args, **kwargs):
		pass

	async def verify(page, url, timeout):
		assert url == DOMAIN + '/profile'
		await emit(DOMAIN + '/api/user/auth/refresh', {'success': True, 'data': {'access_token': 'captured'}})
		await emit(
			'https://other.example/api/user/auth/refresh', {'success': True, 'data': {'access_token': 'foreign'}}
		)
		await emit(DOMAIN + '/api/user/self', {'success': True, 'data': {'access_token': 'wrong-path'}})
		return {'id': 123}

	monkeypatch.setattr(checkin, 'launch_login_context', launch)
	monkeypatch.setattr(checkin, 'prepare_browser_page', prepare)
	monkeypatch.setattr(checkin, 'navigate_login_page', prepare)
	monkeypatch.setattr(checkin, 'verify_browser_login', verify)
	result = await checkin.login_with_credentials(
		'test', AppConfig.load_from_env().providers['anyrouter'], 'anyrouter', 'test', 'test'
	)
	assert result is not None
	assert result.token == 'captured'
	assert result.api_user == '123'
	assert not listeners
