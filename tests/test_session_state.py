import io
import tarfile

import pytest
from cryptography.fernet import Fernet

from scripts.session_state import StateError, restore_state, save_state


def test_encrypted_state_roundtrip_excludes_locks_and_links(tmp_path):
	source = tmp_path / 'source'
	source.mkdir()
	auth = source / '.auth_state'
	auth.mkdir()
	(auth / 'account.json').write_text('{"refresh_cookie":"sensitive-cookie"}')
	(auth / 'account.lock').write_text('locked')
	(auth / 'account.tmp').write_text('incomplete')
	profile = source / '.browser_profiles' / 'account' / 'Default'
	profile.mkdir(parents=True)
	(profile / 'Cookies').write_bytes(b'browser-state\x00')
	(profile / 'SingletonLock').symlink_to('/outside')
	(source / 'unrelated').write_text('not login state')
	archive = tmp_path / 'state.enc'
	cipher = Fernet(Fernet.generate_key())
	save_state(source, archive, cipher)
	assert b'sensitive-cookie' not in archive.read_bytes()
	assert archive.stat().st_mode & 0o777 == 0o600
	destination = tmp_path / 'destination'
	destination.mkdir()
	restore_state(destination, archive, cipher)
	assert (destination / '.auth_state/account.json').read_text() == (auth / 'account.json').read_text()
	assert (destination / '.browser_profiles/account/Default/Cookies').read_bytes() == b'browser-state\x00'
	assert (destination / '.auth_state/account.json').stat().st_mode & 0o777 == 0o600
	assert sorted(path.name for path in (destination / '.auth_state').iterdir()) == ['account.json']
	assert not (destination / 'unrelated').exists()


def test_wrong_key_fails_without_restoring_files(tmp_path):
	archive = tmp_path / 'state.enc'
	save_state(tmp_path, archive, Fernet(Fernet.generate_key()))
	with pytest.raises(StateError, match='解密失败'):
		restore_state(tmp_path, archive, Fernet(Fernet.generate_key()))
	assert not (tmp_path / '.auth_state').exists()


@pytest.mark.parametrize(
	'name,link',
	[
		('../outside', False),
		('/absolute', False),
		('.auth_state/../../outside', False),
		('.env', False),
		('.auth_state/account.lock', False),
		('.browser_profiles/link', True),
	],
)
def test_restore_rejects_unsafe_archive_members(tmp_path, name, link):
	cipher = Fernet(Fernet.generate_key())
	buffer = io.BytesIO()
	with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
		member = tarfile.TarInfo(name)
		if link:
			member.type = tarfile.SYMTYPE
			member.linkname = '/outside'
		tar.addfile(member)
	archive = tmp_path / 'state.enc'
	archive.write_bytes(cipher.encrypt(buffer.getvalue()))
	with pytest.raises(StateError, match='无效路径或文件类型'):
		restore_state(tmp_path, archive, cipher)


def test_restore_rejects_existing_destination_symlink(tmp_path):
	cipher = Fernet(Fernet.generate_key())
	source = tmp_path / 'source'
	(source / '.auth_state').mkdir(parents=True)
	(source / '.auth_state/account.json').write_text('{}')
	archive = tmp_path / 'state.enc'
	save_state(source, archive, cipher)
	destination = tmp_path / 'destination'
	destination.mkdir()
	(destination / '.auth_state').symlink_to(source / '.auth_state')
	with pytest.raises(StateError, match='符号链接'):
		restore_state(destination, archive, cipher)
