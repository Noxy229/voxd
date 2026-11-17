"""Hardware fixtures never depend on the host's devices or installed commands."""
import json
import sys
from types import SimpleNamespace

import pytest

from voxd import hardware as h


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(h, 'ROOT', tmp_path)
    monkeypatch.setattr(h, 'IS_LINUX', True)
    monkeypatch.setattr(h, 'IS_WINDOWS', False)
    monkeypatch.setattr(h, 'IS_MAC', False)
    monkeypatch.setattr(h, '_run', lambda *a, **kw: '')
    monkeypatch.setattr(h.shutil, 'which', lambda name: None)
    monkeypatch.setattr(h.platform, 'machine', lambda: 'x86_64')
    for key in ('XDG_RUNTIME_DIR', 'XDG_CURRENT_DESKTOP', 'DESKTOP_SESSION',
                'XDG_SESSION_TYPE', 'WAYLAND_DISPLAY'):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def put(tree, path, value):
    target = tree / path.lstrip('/')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(value))
    return target


def gpu(tree, slot='0000:03:00.0', vendor='0x1002', driver='amdgpu', vram=16384, gtt=16000):
    base = f'/sys/bus/pci/devices/{slot}'
    for key, value in {'class': '0x030000', 'vendor': vendor, 'device': '0x7550',
                       'mem_info_vram_total': vram * h.MB,
                       'mem_info_gtt_total': gtt * h.MB,
                       'mem_info_vram_used': 512 * h.MB, 'gpu_busy_percent': 12}.items():
        put(tree, base + '/' + key, value)
    target = tree / 'sys/bus/pci/drivers' / driver
    target.mkdir(parents=True, exist_ok=True)
    (tree / base.lstrip('/') / 'driver').symlink_to(target, target_is_directory=True)
    return tree / base.lstrip('/')


def vulkan(tree):
    put(tree, '/usr/lib/libvulkan.so.1', '')
    put(tree, '/usr/share/vulkan/icd.d/radeon.json', '{}')


def test_amd_discrete_and_live(tree):
    gpu(tree)
    vulkan(tree)
    g = h.detect_gpus()[0]
    assert (g.vendor, g.driver, g.integrated, g.vram_mb, g.backend) == (
        'amd', 'amdgpu', False, 16384, 'vulkan')
    assert (g.vram_used_mb, g.busy_percent, g.free_mb()) == (512, 12, 15872)


def test_amd_apu(tree):
    gpu(tree, vram=512, gtt=8192)
    assert h.detect_gpus()[0].integrated is True


def test_primary_discrete_boot_vga_is_not_integrated(tree):
    dev = gpu(tree)
    put(tree, str(dev.relative_to(tree)) + '/boot_vga', '1')
    assert h.detect_gpus()[0].integrated is False


def test_no_gpu(tree):
    assert h.detect_gpus() == []
    assert h.detect().best_gpu is None


def test_nvidia_slot_matching(tree, monkeypatch):
    gpu(tree, vendor='0x10de', driver='nvidia', vram=0)
    put(tree, '/usr/lib/libcuda.so.1', '')
    calls = []
    def run(cmd, **kw):
        calls.append(cmd[0])
        if cmd[0] == 'nvidia-smi':
            return '00000000:03:00.0, NVIDIA RTX, 12288, 123, 45\n'
        return ''
    monkeypatch.setattr(h, '_run', run)
    g = h.detect_gpus()[0]
    assert (g.name, g.vram_mb, g.vram_used_mb, g.busy_percent, g.backend) == (
        'NVIDIA RTX', 12288, 123, 45, 'cuda')
    assert calls.count('nvidia-smi') == 1


def test_no_nvidia_command_for_amd(tree, monkeypatch):
    gpu(tree)
    calls = []
    monkeypatch.setattr(h, '_run', lambda cmd, **kw: calls.append(cmd[0]) or '')
    h.detect()
    assert 'nvidia-smi' not in calls


def test_lspci_reverse_order(tree, monkeypatch):
    gpu(tree)
    gpu(tree, '0000:00:02.0', '0x8086', 'i915', 0)
    monkeypatch.setattr(h, '_run', lambda *a, **kw:
                        '0000:03:00.0 "VGA compatible controller" "AMD" "Radeon RX"\n'
                        '0000:00:02.0 "VGA compatible controller" "Intel" "UHD"\n')
    found = {g.pci_slot: g for g in h.detect_gpus()}
    assert found['0000:03:00.0'].name == 'Radeon RX'
    assert found['0000:00:02.0'].name == 'UHD'
    assert found['0000:00:02.0'].integrated is True


def test_intel_arc(tree):
    gpu(tree, vendor='0x8086', driver='xe', vram=8192)
    assert h.detect_gpus()[0].integrated is False


def cpuinfo(tree, pairs, flags='avx avx2 fma f16c sse4_2 avx512f avx512_vnni avx_vnni amx_tile amx_int8'):
    put(tree, '/proc/cpuinfo', '\n\n'.join(
        f'processor : {i}\nmodel name : Intel Test\nvendor_id : GenuineIntel\n'
        f'physical id : {socket}\ncore id : {core}\nflags : {flags}'
        for i, (socket, core) in enumerate(pairs)))


def test_multi_socket(tree):
    cpuinfo(tree, [(0, 0), (0, 0), (0, 1), (1, 0), (1, 1)])
    c = h.detect_cpu()
    assert (c.physical_cores, c.logical_cores) == (4, 5)


def test_isa(tree):
    cpuinfo(tree, [(0, 0)])
    c = h.detect_cpu()
    assert set(c.flags) == h.ISA_FLAGS - {'asimd', 'neon', 'dotprod', 'sve'}
    assert c.vendor == 'GenuineIntel'


def test_isa_intersection(tree):
    put(tree, '/proc/cpuinfo', 'processor: 0\nflags: avx2 fma\n\nprocessor: 1\nflags: fma')
    assert h.detect_cpu().flags == ['fma']


def test_arm_cpuinfo(tree, monkeypatch):
    monkeypatch.setattr(h.platform, 'machine', lambda: 'aarch64')
    put(tree, '/proc/cpuinfo', 'processor: 0\nCPU implementer: 0x41\nFeatures: asimd asimddp sve')
    c = h.detect_cpu()
    assert c.architecture == 'aarch64'
    assert c.flags == ['asimd', 'dotprod', 'neon', 'sve']


def test_hybrid_types(tree):
    cpuinfo(tree, [(0, i // 2) for i in range(12)] + [(0, i) for i in range(6, 14)])
    put(tree, '/sys/devices/system/cpu/types/cpu_core/cpus', '0-11')
    put(tree, '/sys/devices/system/cpu/types/cpu_atom/cpus', '12-19')
    c = h.detect_cpu()
    assert c.has_hybrid
    assert (c.performance_core_count, c.efficiency_core_count) == (6, 8)
    assert c.performance_cores == list(range(12))


def test_topology_fallback_and_capacity(tree):
    for i in range(6):
        base = f'/sys/devices/system/cpu/cpu{i}'
        put(tree, base + '/topology/core_cpus_list', '0-1' if i < 2 else str(i))
        put(tree, base + '/cpu_capacity', 1024 if i < 2 else 512)
    c = h.detect_cpu()
    assert c.physical_cores == 5
    assert (c.performance_core_count, c.efficiency_core_count) == (1, 4)


def test_frequency_bins_are_not_hybrid(tree):
    for i, freq in enumerate([5000, 4900, 4800]):
        put(tree, f'/sys/devices/system/cpu/cpu{i}/cpufreq/cpuinfo_max_freq', freq)
    assert not h.detect_cpu().has_hybrid


def test_meminfo(tree):
    put(tree, '/proc/meminfo', 'MemTotal: 32768000 kB\nMemAvailable: 16384000 kB\nSwapTotal: 8192000 kB')
    m = h.detect()
    assert (m.ram_mb, m.available_ram_mb, m.swap_total_mb) == (32000, 16000, 8000)
    assert h.total_ram_mb() == 32000


def test_unknown_memory(tree):
    assert h.total_ram_mb() is None
    assert h.detect().tier == 'minimal'


def machine(cores=8, threads=16, total=32768, available=16384, flags=None, battery=False, gpus=None):
    return h.Machine(h.Cpu('test', cores, threads, architecture='x86_64',
                           flags=['avx2'] if flags is None else flags), total, gpus or [], {},
                     available_ram_mb=available, power={'on_battery': battery})


@pytest.mark.parametrize('kwargs,tier', [({}, 'high'), ({'cores': 6}, 'mid'),
    ({'available': 2048}, 'minimal'), ({'threads': 2}, 'minimal'),
    ({'flags': []}, 'minimal'), ({'total': 6144}, 'low'),
    ({'cores': 4}, 'low'), ({'battery': True}, 'low')])
def test_tiers(kwargs, tier):
    assert machine(**kwargs).tier == tier


def test_gpu_tier_requires_discrete_usable_capacity():
    g = h.Gpu('amd', 'test', 8192, 'vulkan', integrated=False)
    assert machine(gpus=[g]).tier == 'gpu'
    g.integrated = True
    assert machine(gpus=[g]).tier == 'high'
    g.integrated, g.backend = False, None
    assert machine(gpus=[g]).tier == 'high'


def test_hybrid_laptop_battery(tree):
    gpu(tree, vendor='0x8086', driver='i915', vram=0)
    gpu(tree, '0000:04:00.0', '0x10de', 'nvidia', 8192)
    put(tree, '/sys/class/dmi/id/chassis_type', '10')
    put(tree, '/sys/class/power_supply/BAT0/type', 'Battery')
    put(tree, '/sys/class/power_supply/BAT0/status', 'Discharging')
    put(tree, '/sys/class/power_supply/AC/type', 'Mains')
    put(tree, '/sys/class/power_supply/AC/online', '0')
    assert h.detect_power() == {'portable': True, 'on_battery': True, 'ac_online': False}
    assert sorted(g.integrated for g in h.detect_gpus()) == [False, True]


def test_peripheral_battery_is_not_system_power(tree):
    put(tree, '/sys/class/dmi/id/chassis_type', '3')
    for key, value in {'type': 'Battery', 'scope': 'Device', 'status': 'Discharging'}.items():
        put(tree, '/sys/class/power_supply/mouse/' + key, value)
    assert h.detect_power()['on_battery'] is False


def test_injection_and_audio(tree, monkeypatch):
    monkeypatch.setenv('XDG_CURRENT_DESKTOP', 'KDE')
    monkeypatch.setenv('XDG_SESSION_TYPE', 'wayland')
    monkeypatch.setenv('XDG_RUNTIME_DIR', '/run/user/1000')
    put(tree, '/run/user/1000/pipewire-0', '')
    put(tree, '/proc/123/comm', 'ydotoold')
    put(tree, '/dev/uinput', '')
    monkeypatch.setattr(h.shutil, 'which', lambda name: '/bin/' + name)
    s = h.detect_desktop()
    assert (s['compositor'], s['audio_server']) == ('kwin', 'pipewire')
    assert s['injection']['ready'] and s['injection']['uinput_writable']


def test_kwin_wtype_alone_not_ready(tree, monkeypatch):
    monkeypatch.setenv('XDG_CURRENT_DESKTOP', 'KDE')
    monkeypatch.setenv('XDG_SESSION_TYPE', 'wayland')
    monkeypatch.setattr(h.shutil, 'which', lambda name: name if name == 'wtype' else None)
    assert not h.detect_desktop()['injection']['ready']


def test_backend_evidence(tree):
    g = h.Gpu('amd', 'test')
    put(tree, '/dev/kfd', '')
    assert not h.compute_backends([g])['rocm']['available']
    put(tree, '/opt/rocm/lib/libamdhip64.so', '')
    assert h.compute_backends([g])['rocm']['available']
    put(tree, '/usr/lib/libvulkan.so.1', '')
    assert not h.has_vulkan()
    vulkan(tree)
    assert h.has_vulkan()


def test_npu_driver(tree):
    put(tree, '/dev/accel/accel0', '')
    target = tree / 'sys/bus/pci/drivers/intel_vpu'
    target.mkdir(parents=True)
    dev = tree / 'sys/class/accel/accel0/device'
    dev.mkdir(parents=True)
    (dev / 'driver').symlink_to(target)
    assert h.compute_backends([])['npu']['available']


class Key:
    def __init__(self, name):
        self.name = name

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def test_windows_registry_vram(tree, monkeypatch):
    def enum(key, index):
        if index > 0:
            raise OSError('end')
        return '0000'
    def query(key, name):
        return ('NVIDIA RTX' if name == 'DriverDesc' else 16 * 1024 * h.MB, 0)
    registry = SimpleNamespace(HKEY_LOCAL_MACHINE=1, OpenKey=lambda key, path: Key(path),
                               EnumKey=enum, QueryValueEx=query)
    monkeypatch.setitem(sys.modules, 'winreg', registry)
    assert h._windows_vram() == {'nvidia rtx': 16384}
    monkeypatch.setattr(h, '_run', lambda *a, **kw: json.dumps(
        {'Name': 'NVIDIA RTX', 'AdapterRAM': 0, 'AdapterCompatibility': 'NVIDIA'}))
    assert h._gpus_windows()[0].vram_mb == 16384


def test_windows_version_directml(tree, monkeypatch):
    monkeypatch.setattr(h, 'IS_WINDOWS', True)
    monkeypatch.setattr(sys, 'getwindowsversion', lambda: SimpleNamespace(build=22621), raising=False)
    monkeypatch.setenv('SystemRoot', '/Windows')
    put(tree, '/Windows/System32/d3d12.dll', '')
    assert h.detect_desktop()['win11'] is True
    assert h.compute_backends([])['directml']['available']


def test_json_and_flat_capabilities(tree):
    gpu(tree)
    m = h.detect()
    json.dumps(m.to_dict())
    json.dumps(m.capabilities())
    assert not any(isinstance(v, dict) for v in m.capabilities().values())
    assert 'Processor' in dict(m.summary())


def test_detect_never_imports_runtimes(tree, monkeypatch):
    def fail(*args):
        raise AssertionError('heavy import')
    monkeypatch.setattr(h.importlib, 'import_module', fail)
    h.detect()


def test_runtime_provider_evidence(tree, monkeypatch):
    monkeypatch.setattr(h.importlib, 'import_module', lambda name: SimpleNamespace(
        get_available_providers=lambda: ['CPUExecutionProvider']))
    monkeypatch.setattr(h.importlib.util, 'find_spec', lambda name: SimpleNamespace(
        submodule_search_locations=['/site/sherpa_onnx']))
    put(tree, '/site/sherpa_onnx/lib/libonnxruntime_providers_cuda.so', '')
    reports = h.runtime_providers()['sources']
    assert reports[0]['providers'] == ['CPUExecutionProvider']
    assert reports[1]['providers'][0].endswith('libonnxruntime_providers_cuda.so')


def test_malformed_files(tree):
    put(tree, '/proc/meminfo', 'MemTotal: nonsense')
    put(tree, '/sys/bus/pci/devices/0000:00:00.0/class', 'not a class')
    put(tree, '/proc/cpuinfo', 'processor: x\ncore id: ?')
    assert h.detect().to_dict()['ram_mb'] is None


def test_apu_id_without_memory_evidence(tree):
    dev = gpu(tree, vram=4096)
    (dev / 'device').write_text('0x164e')
    assert h.detect_gpus()[0].integrated is True


def test_invalid_cpu_ranges_are_bounded():
    assert h._cpulist('0-999999999') == []
    assert h._cpulist('x') == []
    assert h._cpulist('2-1') == []
    assert h._cpulist('0-2,2,5') == [0, 1, 2, 5]


def test_live_read_failure_is_unknown(tree):
    dev = gpu(tree)
    g = h.detect_gpus()[0]
    (dev / 'gpu_busy_percent').unlink()
    (dev / 'mem_info_vram_used').write_text('bad')
    h.refresh_gpu_live(g)
    assert g.vram_used_mb is None and g.busy_percent is None
    assert g.free_mb() is None


def test_windows_cpu_registry_and_feature_api(tree, monkeypatch):
    registry = SimpleNamespace(HKEY_LOCAL_MACHINE=1, OpenKey=lambda *a: Key('cpu'),
        QueryValueEx=lambda key, name: (
            'Test CPU' if name == 'ProcessorNameString' else 'GenuineIntel', 0))
    monkeypatch.setitem(sys.modules, 'winreg', registry)
    kernel = SimpleNamespace(IsProcessorFeaturePresent=lambda code: code in (38, 39, 40))
    monkeypatch.setattr(h.ctypes, 'windll', SimpleNamespace(kernel32=kernel), raising=False)
    monkeypatch.setattr(h, 'IS_WINDOWS', True)
    monkeypatch.setattr(h, '_run', lambda *a, **kw: '14')
    cpu = h.detect_cpu()
    assert (cpu.name, cpu.vendor, cpu.physical_cores) == ('Test CPU', 'GenuineIntel', 14)
    assert cpu.flags == ['sse4_2', 'avx', 'avx2']


def test_windows_memory_and_power_api(tree, monkeypatch):
    def memory(pointer):
        state = pointer._obj
        state.total = 32 * 1024 * h.MB
        state.available = 12 * 1024 * h.MB
        return 1
    def power(pointer):
        state = pointer._obj
        state.ac, state.flags = 0, 1
        return 1
    monkeypatch.setattr(h, 'IS_LINUX', False)
    monkeypatch.setattr(h, 'IS_WINDOWS', True)
    kernel = SimpleNamespace(GlobalMemoryStatusEx=memory, GetSystemPowerStatus=power)
    monkeypatch.setattr(h.ctypes, 'windll', SimpleNamespace(kernel32=kernel), raising=False)
    assert h._memory() == (32768, 12288, None)
    assert h.detect_power() == {'on_battery': True, 'ac_online': False, 'portable': True}


def test_backend_access_denied(tree, monkeypatch):
    gpu(tree)
    put(tree, '/dev/kfd', '')
    put(tree, '/usr/lib/libamdhip64.so', '')
    monkeypatch.setattr(h.os, 'access', lambda *args: False)
    assert not h.compute_backends(h.detect_gpus())['rocm']['available']


def test_cli_json(tree, capsys):
    h.main(['--json'])
    assert json.loads(capsys.readouterr().out)['tier'] == 'minimal'


def test_sherpa_cpu_wheel_reports_cpu_without_ort(monkeypatch):
    def absent(name):
        raise ImportError(name)
    monkeypatch.setattr(h.importlib, 'import_module', absent)
    monkeypatch.setattr(h.importlib.util, 'find_spec', lambda name: SimpleNamespace(
        submodule_search_locations=[]))
    report = h.runtime_providers()
    assert 'CPUExecutionProvider' in report['providers']
    assert any('sherpa_onnx CPU' in source['source'] for source in report['sources'])
