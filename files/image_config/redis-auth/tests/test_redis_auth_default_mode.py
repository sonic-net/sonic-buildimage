"""Verify the default policy for the initial virtual rollout."""

import json

import pytest

import redis_auth_startup as startup


def write(path, value):
    path.write_text(json.dumps(value))


@pytest.fixture
def deployment(root_directory, monkeypatch):
    marker = root_directory / 'build-enabled'
    marker.write_text('y\n')
    monkeypatch.setattr(startup, 'BUILD_SETTING', marker)

    def configure(image='vs', platform='x86_64-kvm_x86_64-r0', hwsku='Force10-S6000',
                  role='ToRRouter', count=1, **metadata):
        directory = root_directory / platform
        directory.mkdir()
        (directory / 'asic.conf').write_text(f'NUM_ASIC={count}\n')
        monkeypatch.setattr(startup, 'platform_directory', lambda: directory)
        write(startup.CONFIG / 'sonic_version.yml', {'asic_type': image})
        write(startup.CONFIG / 'config_db.json', {'DEVICE_METADATA': {'localhost': {
            'platform': platform, 'hwsku': hwsku, 'type': role, **metadata}}})
        return root_directory / 'redis-auth.json', root_directory / 'runtime'

    return configure


@pytest.mark.parametrize('image,overrides,process_count', [
    ('vs', {}, 2),
    ('vpp', {}, 2),
    ('vs', {'platform': 'x86_64-kvm_x86_64_4_asic-r0', 'hwsku': 'msft_four_asic_vs',
            'role': 'LeafRouter', 'count': 4}, 10),
])
def test_default_enforces_on_qualified_virtual_layout(deployment, image, overrides, process_count):
    intent, runtime = deployment(image=image, **overrides)
    selected = startup.prepare_selected(intent_path=intent, runtime=runtime)
    assert len(selected) == process_count
    assert startup.runtime_required(runtime=runtime)
    assert not intent.exists()
    assert set(selected) == set(json.loads((runtime / 'server/instances.json').read_text()))


@pytest.mark.parametrize('overrides', [
    {'image': 'broadcom', 'platform': 'x86_64-accton_as7726_32x-r0'},
    {'image': 'vpp', 'platform': 'x86_64-accton_as7726_32x-r0'},
    {'image': 'alpinevs'},
    {'image': ['vs']},
    {'hwsku': 'unknown'},
    {'role': 'LeafRouter'},
    {'subtype': 'DualToR'},
    {'switch_type': 'voq'},
    {'platform': 'x86_64-kvm_x86_64_6_asic-r0', 'count': 6},
    {'image': 'vpp', 'platform': 'x86_64-kvm_x86_64_4_asic-r0',
     'hwsku': 'msft_four_asic_vs', 'role': 'LeafRouter', 'count': 4},
])
def test_other_deployments_default_to_legacy(deployment, overrides):
    intent, runtime = deployment(**overrides)
    assert startup.prepare_selected(intent_path=intent, runtime=runtime) == []
    assert not startup.runtime_required(runtime=runtime)
    assert not runtime.exists()


@pytest.mark.parametrize('path,content', [
    ('config_db.json', None),
    ('sonic_version.yml', None),
    ('sonic_version.yml', 'asic_type: ['),
    ('enable_multidb', ''),
    ('database_config.json', '{}'),
])
def test_incomplete_or_unsupported_boot_stays_legacy(deployment, path, content):
    intent, runtime = deployment()
    setting = startup.CONFIG / path
    if content is None:
        setting.unlink()
    else:
        setting.write_text(content)
    assert startup.prepare_selected(intent_path=intent, runtime=runtime) == []
    assert not runtime.exists()


def test_custom_process_inventory_stays_legacy(deployment):
    intent, runtime = deployment()
    instances = startup.configured_instances([''])
    instances['custom'] = {
        'hostname': '127.0.0.1', 'port': 6385, 'unix_socket_path': '/var/run/redis/custom.sock',
    }
    write(startup.CONFIG / 'database_config.json', {'INSTANCES': instances})
    assert startup.prepare_selected(intent_path=intent, runtime=runtime) == []
    assert not runtime.exists()


@pytest.mark.parametrize('setting', [{}, {'mode': 'legacy'}, {'tcp_exceptions': ['redis_bmp']}])
def test_saved_legacy_policy_overrides_image_default(deployment, setting):
    intent, runtime = deployment()
    write(intent, setting)
    assert startup.prepare_selected(intent_path=intent, runtime=runtime) == []
    assert json.loads(intent.read_text()) == setting
    assert not runtime.exists()


def test_explicit_enforcement_remains_available_on_local_hardware(deployment):
    intent, runtime = deployment(image='broadcom', platform='x86_64-accton_as7726_32x-r0')
    write(intent, {'mode': 'enforce', 'tcp_exceptions': ['redis_bmp']})
    assert startup.prepare_selected(intent_path=intent, runtime=runtime) == ['redis']


def test_explicit_enforcement_still_rejects_unsupported_metadata(deployment):
    intent, runtime = deployment(switch_type='voq')
    write(intent, {'mode': 'enforce'})
    with pytest.raises(startup.CredentialStateError, match='device metadata'):
        startup.prepare_selected(intent_path=intent, runtime=runtime)
    assert not startup.boot_file(runtime).exists()


def test_boot_uses_saved_metadata_during_upgrade(deployment):
    intent, runtime = deployment()
    saved = startup.CONFIG / 'old_config'
    saved.mkdir()
    (startup.CONFIG / 'config_db.json').rename(saved / 'config_db.json')
    (startup.CONFIG / 'pending_config_migration').touch()
    assert startup.prepare_selected(intent_path=intent, runtime=runtime) == ['redis', 'redis_bmp']


def test_disabled_build_cannot_enable_qualified_virtual_default(deployment):
    intent, runtime = deployment()
    startup.BUILD_SETTING.write_text('n\n')
    assert startup.prepare_selected(intent_path=intent, runtime=runtime) == []
    assert not runtime.exists()
