"""Encrypt rotating login state before persisting it in GitHub Actions caches."""

import argparse
import io
import os
import tarfile
from pathlib import Path, PurePosixPath

from cryptography.fernet import Fernet, InvalidToken

STATE_ROOTS = ('.auth_state', '.browser_profiles')
DEFAULT_ARCHIVE = '.checkin-state.enc'


class StateError(Exception):
	"""An actionable error that never includes credentials or archive contents."""


def allowed_path(name: str) -> bool:
	path = PurePosixPath(name)
	return (
		not path.is_absolute()
		and '..' not in path.parts
		and len(path.parts) > 1
		and path.parts[0] in STATE_ROOTS
		and (path.parts[0] != '.auth_state' or (len(path.parts) == 2 and path.suffix == '.json'))
	)


def cipher_from_env() -> Fernet | None:
	key = os.getenv('CHECKIN_STATE_KEY', '').strip()
	if not key:
		return None
	try:
		return Fernet(key.encode('ascii'))
	except (ValueError, UnicodeError) as exc:
		raise StateError('CHECKIN_STATE_KEY 无效，请使用 keygen 生成密钥') from exc


def save_state(root: Path, archive: Path, cipher: Fernet) -> None:
	buffer = io.BytesIO()
	with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
		for directory in STATE_ROOTS:
			base = root / directory
			if base.is_symlink():
				raise StateError('登录状态目录不能是符号链接')
			for path in sorted(base.rglob('*')):
				inside_state = (path, *path.parents)
				if not path.is_file() or any(
					parent.is_symlink() for parent in inside_state if parent == base or base in parent.parents
				):
					continue
				name = path.relative_to(root).as_posix()
				if not allowed_path(name) or path.name.endswith(('.lock', '.tmp')) or path.name.startswith('Singleton'):
					continue
				tar.add(path, arcname=name, recursive=False)
	fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
	with os.fdopen(fd, 'wb') as stream:
		stream.write(cipher.encrypt(buffer.getvalue()))
	os.chmod(archive, 0o600)


def restore_state(root: Path, archive: Path, cipher: Fernet) -> None:
	if not archive.exists():
		print('没有历史登录状态，将使用账号配置登录')
		return
	try:
		plaintext = cipher.decrypt(archive.read_bytes())
	except InvalidToken as exc:
		raise StateError('登录状态解密失败，请确认 CHECKIN_STATE_KEY；更换密钥时先删除旧登录状态缓存') from exc
	try:
		with tarfile.open(fileobj=io.BytesIO(plaintext), mode='r:gz') as tar:
			members = tar.getmembers()
			# Validate the entire archive before writing anything, including existing destination symlinks.
			for member in members:
				if not member.isfile() or not allowed_path(member.name):
					raise StateError('登录状态压缩包包含无效路径或文件类型')
				target = root / member.name
				if any(path.is_symlink() for path in (target, *target.parents)):
					raise StateError('登录状态恢复路径不能包含符号链接')
			for member in members:
				target = root / member.name
				target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
				source = tar.extractfile(member)
				if source is None:
					raise StateError('无法读取登录状态文件')
				fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
				with source, os.fdopen(fd, 'wb') as stream:
					stream.write(source.read())
				os.chmod(target, 0o600)
	except (tarfile.TarError, EOFError) as exc:
		raise StateError('登录状态压缩包损坏') from exc


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument('command', choices=('keygen', 'save', 'restore'))
	parser.add_argument('--file', type=Path, default=Path(DEFAULT_ARCHIVE))
	args = parser.parse_args()
	if args.command == 'keygen':
		print(Fernet.generate_key().decode('ascii'))
		return 0
	try:
		cipher = cipher_from_env()
		if cipher is None:
			print('未设置 CHECKIN_STATE_KEY，跳过跨运行登录状态保存')
			return 0
		operation = save_state if args.command == 'save' else restore_state
		operation(Path.cwd(), args.file, cipher)
		return 0
	except StateError as exc:
		print(str(exc))
		return 1
	except OSError:
		# OS errors may contain profile filenames; keep logs free of account-specific data.
		print('登录状态处理失败。检查 CHECKIN_STATE_KEY、缓存及目录权限；未输出凭据。')
		return 1


if __name__ == '__main__':
	raise SystemExit(main())
