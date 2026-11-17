"""Cheap, best-effort hardware evidence for model selection.

Backend evidence describes installed system prerequisites, not a successful model
execution. Call runtime_providers() explicitly to inspect Python runtimes.
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import importlib
import importlib.util
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")
IS_MAC = sys.platform == "darwin"
ROOT = Path("/")
MB = 1024 * 1024


def _root(path: str | Path) -> Path:
    """All filesystem probes pass here; replace ROOT for isolated fixtures."""
    return ROOT / str(path).lstrip("/")


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except (OSError, ValueError):
        return ""


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except (OSError, ValueError):
        return False


def _glob(path: Path, pattern: str) -> list[Path]:
    try:
        return sorted(path.glob(pattern))
    except (OSError, ValueError):
        return []


def _integer(value) -> int | None:
    try:
        n = int(value)
        return n if n >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def _number(path: Path, divisor=1) -> int | None:
    n = _integer(_read(path))
    return n // divisor if n is not None else None


def _run(cmd, timeout=0.10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _cpulist(text: str) -> list[int]:
    try:
        out = set()
        for part in text.split(","):
            bounds = [int(v) for v in part.strip().split("-")]
            lo, hi = bounds[0], bounds[-1]
            if len(bounds) > 2 or not 0 <= lo <= hi < 65536:
                return []
            out.update(range(lo, hi + 1))
        return sorted(out)
    except ValueError:
        return []


@dataclass
class Cpu:
    name: str
    physical_cores: int | None
    logical_cores: int
    # CPU numbers (threads), retained for affinity selection by existing callers.
    efficiency_cores: list[int] = field(default_factory=list)
    performance_cores: list[int] = field(default_factory=list)
    architecture: str | None = None
    vendor: str | None = None
    flags: list[str] | None = None
    performance_core_count: int | None = None
    efficiency_core_count: int | None = None

    @property
    def has_hybrid(self) -> bool:
        return bool(self.efficiency_cores and self.performance_cores)


# Known AMD APU display functions; retain the memory heuristic for newer IDs.
AMD_APU_IDS = {"0x1636", "0x1638", "0x164c", "0x1681", "0x15bf", "0x164e"}


ISA_FLAGS = frozenset("sse4_2 avx avx2 fma f16c avx512f avx512_vnni avx_vnni "
                      "amx_tile amx_int8 asimd neon dotprod sve".split())


def _windows_cpu() -> tuple[str | None, str | None, list[str] | None]:
    name = vendor = None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            name = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
            vendor = winreg.QueryValueEx(key, "VendorIdentifier")[0].strip()
    except (ImportError, OSError, AttributeError):
        pass
    flags = None
    try:
        probe = ctypes.windll.kernel32.IsProcessorFeaturePresent
        flags = [flag for flag, code in (("sse4_2", 38), ("avx", 39),
                                         ("avx2", 40), ("avx512f", 41), ("dotprod", 43))
                 if probe(code)]
    except (AttributeError, OSError):
        pass
    return name, vendor, flags


def detect_cpu() -> Cpu:
    logical = os.cpu_count() or 1
    cpu = Cpu(platform.processor() or "unknown", None, logical,
              architecture=platform.machine().lower() or None)
    if IS_WINDOWS:
        name, cpu.vendor, cpu.flags = _windows_cpu()
        cpu.name = name or os.environ.get("PROCESSOR_IDENTIFIER", cpu.name)
        ps = _run(["powershell", "-NoProfile", "-Command",
                   "(Get-CimInstance Win32_Processor | "
                   "Measure-Object NumberOfCores -Sum).Sum"], timeout=15)
        cpu.physical_cores = _integer(ps.strip()) or None
        return cpu
    if not IS_LINUX:
        return cpu
    text = _read(_root("/proc/cpuinfo"))
    records = [dict(re.findall(r"^([^:\n]+)\s*:\s*(.*)$", block, re.M))
               for block in text.split("\n\n") if block.strip()]
    records = [{k.strip(): v.strip() for k, v in record.items()} for record in records]
    if records:
        cpu.logical_cores = sum("processor" in r for r in records) or logical
        cpu.name = next((r[k] for r in records for k in ("model name", "Processor", "Hardware")
                         if r.get(k)), cpu.name)
        cpu.vendor = records[0].get("vendor_id") or records[0].get("CPU implementer")
        flag_sets = [set((r.get("flags") or r.get("Features", "")).split())
                     for r in records if "flags" in r or "Features" in r]
        if flag_sets:
            flags = set.intersection(*flag_sets)
            if "asimddp" in flags:
                flags.add("dotprod")
            if "asimd" in flags:
                flags.add("neon")
            cpu.flags = sorted(flags & ISA_FLAGS)
    pairs = {(r["physical id"], r["core id"]) for r in records
             if "physical id" in r and "core id" in r}
    complete = records and all("physical id" in r and "core id" in r for r in records)
    cores = _glob(_root("/sys/devices/system/cpu"), "cpu[0-9]*")
    siblings = {int(c.name[3:]): tuple(_cpulist(_read(c / "topology/core_cpus_list")))
                for c in cores if c.name[3:].isdigit()}
    known = {v for v in siblings.values() if v}
    cpu.physical_cores = len(pairs) if complete else len(known) or None
    for base in ("/sys/devices/system/cpu/types", "/sys/bus/event_source/devices"):
        perf = _cpulist(_read(_root(base) / "cpu_core/cpus"))
        eff = _cpulist(_read(_root(base) / "cpu_atom/cpus"))
        if perf and eff:
            cpu.performance_cores, cpu.efficiency_cores = perf, eff
            break
    if not cpu.has_hybrid:
        for suffix in ("cpu_capacity", "cpufreq/cpuinfo_max_freq"):
            values = {int(c.name[3:]): _number(c / suffix)
                      for c in cores if c.name[3:].isdigit()}
            values = {i: v for i, v in values.items() if v}
            # Small turbo-bin differences do not imply distinct core classes.
            if values and min(values.values()) < max(values.values()) * 0.85:
                high = max(values.values())
                cpu.performance_cores = sorted(i for i, v in values.items() if v >= high * .85)
                cpu.efficiency_cores = sorted(i for i, v in values.items() if v < high * .85)
                break
    def count(ids):
        identities = []
        for i in ids:
            if siblings.get(i):
                identities.append(siblings[i])
            else:
                record = next((r for r in records if r.get("processor") == str(i)), {})
                if "physical id" not in record or "core id" not in record:
                    return None
                identities.append((record["physical id"], record["core id"]))
        return len(set(identities)) or None
    cpu.performance_core_count = count(cpu.performance_cores)
    cpu.efficiency_core_count = count(cpu.efficiency_cores)
    return cpu


@dataclass
class Gpu:
    vendor: str
    name: str
    vram_mb: int | None = None
    backend: str | None = None
    vram_used_mb: int | None = None
    busy_percent: int | None = None
    _sysfs: str | None = None
    pci_slot: str | None = None
    vendor_id: str | None = None
    device_id: str | None = None
    driver: str | None = None
    integrated: bool | None = None
    gtt_mb: int | None = None

    def free_mb(self) -> int | None:
        if self.vram_mb is None or self.vram_used_mb is None:
            return None
        return max(0, self.vram_mb - self.vram_used_mb)


def _driver(path: Path) -> str | None:
    try:
        return (path / "driver").resolve(strict=True).name
    except (OSError, RuntimeError):
        return None


def _nvidia_live(gpus: list[Gpu]) -> None:
    if not any(g.vendor == "nvidia" for g in gpus):
        return
    smi = _run(["nvidia-smi", "--query-gpu=pci.bus_id,name,memory.total,memory.used,utilization.gpu",
                "--format=csv,noheader,nounits"])
    for line in smi.splitlines():
        row = [v.strip() for v in line.split(",")]
        if len(row) != 5:
            continue
        slot = row[0].lower()
        if slot.count(":") == 2:
            slot = slot[-12:]
        gpu = next((g for g in gpus if g.pci_slot == slot or
                    (not g.pci_slot and g.name == row[1])), None)
        if gpu:
            gpu.name = row[1]
            gpu.vram_mb, gpu.vram_used_mb, gpu.busy_percent = map(_integer, row[2:])


def _gpus_linux() -> list[Gpu]:
    out = []
    for dev in _glob(_root("/sys/bus/pci/devices"), "*"):
        if not _read(dev / "class").startswith("0x03"):
            continue
        vid, did = _read(dev / "vendor"), _read(dev / "device")
        vendor = {"0x1002": "amd", "0x10de": "nvidia", "0x8086": "intel"}.get(vid, "unknown")
        gpu = Gpu(vendor, f"{vendor} {did}", _number(dev / "mem_info_vram_total", MB),
                  _sysfs=str(dev), pci_slot=dev.name, vendor_id=vid or None,
                  device_id=did or None, driver=_driver(dev),
                  gtt_mb=_number(dev / "mem_info_gtt_total", MB))
        if gpu.vram_mb is None:
            gpu.vram_mb = _number(dev / "lmem_total_bytes", MB)
        if vendor == "nvidia":
            gpu.integrated = False
        elif gpu.driver == "amdgpu":
            if did in AMD_APU_IDS:
                gpu.integrated = True
            elif gpu.vram_mb is not None and gpu.vram_mb >= 1024:
                gpu.integrated = False
            elif gpu.vram_mb is not None and gpu.gtt_mb is not None:
                gpu.integrated = gpu.gtt_mb >= 1024
        elif vendor == "intel" and gpu.driver in ("i915", "xe"):
            gpu.integrated = not bool(gpu.vram_mb)
        if vendor != "nvidia":
            refresh_gpu_live(gpu)
        out.append(gpu)
    if out:
        for line in _run(["lspci", "-Dmm", "-nn"]).splitlines():
            try:
                parts = shlex.split(line)
            except ValueError:
                continue
            if len(parts) >= 4:
                gpu = next((g for g in out if g.pci_slot == parts[0].lower()), None)
                if gpu:
                    gpu.name = parts[3]
                    if gpu.vendor == "intel" and "arc" in gpu.name.lower():
                        gpu.integrated = False
        _nvidia_live(out)
    return out


def _windows_vram() -> dict[str, int]:
    out = {}
    try:
        import winreg
        path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as parent:
            for index in range(1024):
                try:
                    name = winreg.EnumKey(parent, index)
                except OSError:
                    break
                if not re.fullmatch(r"\d{4}", name):
                    continue
                try:
                    with winreg.OpenKey(parent, name) as key:
                        desc = winreg.QueryValueEx(key, "DriverDesc")[0]
                        size = winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0]
                        if isinstance(size, bytes):
                            size = int.from_bytes(size, "little")
                        size = _integer(size)
                        if size:
                            out[desc.casefold()] = size // MB
                except (OSError, TypeError, AttributeError):
                    continue
    except (ImportError, OSError, AttributeError):
        pass
    return out


def _gpus_windows() -> list[Gpu]:
    registry = _windows_vram()
    ps = _run(["powershell", "-NoProfile", "-Command",
               "Get-CimInstance Win32_VideoController | "
               "Select-Object Name,AdapterRAM,AdapterCompatibility | ConvertTo-Json -Compress"],
              timeout=15)
    try:
        data = json.loads(ps)
    except (ValueError, TypeError):
        data = []
    if isinstance(data, dict):
        data = [data]
    out = []
    for row in data if isinstance(data, list) else []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "unknown")
        low = (name + str(row.get("AdapterCompatibility", ""))).lower()
        vendor = next((v for v, words in (("nvidia", ("nvidia",)),
                      ("amd", ("amd", "radeon")), ("intel", ("intel",)))
                       if any(w in low for w in words)), "unknown")
        ram = _integer(row.get("AdapterRAM"))
        vram = registry.get(name.casefold())
        if vram is None and ram and ram < 2**32 - 1:
            vram = ram // MB
        out.append(Gpu(vendor, name, vram, integrated=False if vendor == "nvidia" else None))
    for name, vram in registry.items():
        if not any(g.name.casefold() == name for g in out):
            vendor = "nvidia" if "nvidia" in name else "amd" if "radeon" in name else "unknown"
            out.append(Gpu(vendor, name, vram))
    _nvidia_live(out)
    return out


@lru_cache(maxsize=32)
def _find_library(name: str) -> str | None:
    try:
        return ctypes.util.find_library(name)
    except (OSError, subprocess.SubprocessError):
        return None


def _library(name: str, filename: str) -> bool:
    directories = ("/usr/lib", "/usr/lib64", "/lib", "/lib64", "/lib/x86_64-linux-gnu",
                   "/usr/lib/wsl/lib", "/usr/lib/x86_64-linux-gnu",
                   "/usr/lib/aarch64-linux-gnu", "/opt/rocm/lib", "/opt/rocm/lib64")
    if any(_exists(_root(d).joinpath(filename)) for d in directories):
        return True
    # Fixtures must not inherit host libraries. Cache the ldconfig fallback;
    # common installations take the filesystem-only path above.
    return bool(_find_library(name)) if ROOT == Path("/") else False


def compute_backends(gpus: list[Gpu]) -> dict[str, dict]:
    """Return prerequisite evidence; no heavy runtime import or GPU context creation."""
    nv = any(g.vendor == "nvidia" for g in gpus)
    amd = any(g.vendor == "amd" for g in gpus)
    if IS_WINDOWS:
        system32 = _root(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")
        cuda = nv and _exists(system32 / "nvcuda.dll")
        vulkan = _exists(system32 / "vulkan-1.dll")
        directml = any(_exists(system32 / f) for f in ("DirectML.dll", "d3d12.dll"))
        rocm = npu = False
    else:
        cuda = nv and _library("cuda", "libcuda.so.1")
        kfd = _root("/dev/kfd")
        rocm = amd and _exists(kfd) and os.access(kfd, os.R_OK) and _library("amdhip64", "libamdhip64.so")
        vulkan = _library("vulkan", "libvulkan.so.1") and any(
            _glob(_root(d), "*.json") for d in ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d"))
        directml = False
        npu = any(_driver(p / "device") in ("intel_vpu", "amdxdna")
                  and _exists(_root("/dev/accel").joinpath(p.name))
                  for p in _glob(_root("/sys/class/accel"), "accel*"))
    openvino = _library("openvino", "libopenvino.so")
    evidence = {
        "cuda": (cuda, "NVIDIA device and CUDA driver library"),
        "rocm": (rocm, "AMD device, readable /dev/kfd and HIP library"),
        "vulkan": (vulkan, "Vulkan loader" if IS_WINDOWS else "Vulkan loader and ICD manifest"),
        "directml": (directml, "DirectML.dll or d3d12 available; runtime provider required"),
        "npu": (npu, "accel device with intel_vpu or amdxdna driver"),
        "openvino": (openvino, "OpenVINO runtime library"),
    }
    return {key: {"available": bool(ok), "reason": reason if ok else f"Missing: {reason}"}
            for key, (ok, reason) in evidence.items()}


def has_vulkan() -> bool:
    return compute_backends([])["vulkan"]["available"]


def _backend_for(g: Gpu, evidence=None) -> str | None:
    if g.vendor == "apple":
        return "metal"
    evidence = evidence if evidence is not None else compute_backends([g])
    choices = (["cuda"] if g.vendor == "nvidia" else [])
    return next((b for b in choices + ["directml", "vulkan"] + (["rocm"] if g.vendor == "amd" else []) if evidence[b]["available"]), None)


def detect_gpus() -> list[Gpu]:
    try:
        gpus = _gpus_windows() if IS_WINDOWS else _gpus_linux() if IS_LINUX else []
        if IS_MAC:
            gpus = [Gpu("apple", platform.processor() or "Apple Silicon", backend="metal")]
        evidence = compute_backends(gpus)
        for g in gpus:
            g.backend = _backend_for(g, evidence)
        return sorted(gpus, key=lambda g: g.vram_mb or 0, reverse=True)
    except (OSError, ValueError, AttributeError):
        return []


def refresh_gpu_live(g: Gpu) -> Gpu:
    if g.vendor == "nvidia":
        _nvidia_live([g])
    elif g._sysfs:
        # _sysfs already contains a rooted path, retained for old callers.
        dev = Path(g._sysfs)
        g.vram_used_mb = _number(dev / "mem_info_vram_used", MB)
        g.busy_percent = _number(dev / "gpu_busy_percent")
    return g


def _memory() -> tuple[int | None, int | None, int | None]:
    if IS_LINUX:
        values = dict(re.findall(r"^(MemTotal|MemAvailable|SwapTotal):\s*(\d+) kB",
                                 _read(_root("/proc/meminfo")), re.M))
        return tuple(int(values[k]) // 1024 if k in values else None
                     for k in ("MemTotal", "MemAvailable", "SwapTotal"))
    if IS_WINDOWS:
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                (n, ctypes.c_uint64) for n in ("total", "available", "page_total", "page_available",
                                               "virtual", "virtual_available", "extended")]
        state = MemoryStatus()
        state.length = ctypes.sizeof(state)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
                return state.total // MB, state.available // MB, None
        except (AttributeError, OSError):
            pass
    return None, None, None


def total_ram_mb() -> int | None:
    return _memory()[0]


def detect_power() -> dict:
    result = {"on_battery": None, "ac_online": None, "portable": None}
    if IS_WINDOWS:
        class PowerStatus(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ubyte) for n in ("ac", "flags", "percent", "reserved")] + [
                ("life", ctypes.c_uint32), ("full_life", ctypes.c_uint32)]
        state = PowerStatus()
        try:
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(state)):
                result["ac_online"] = bool(state.ac) if state.ac in (0, 1) else None
                result["on_battery"] = state.ac == 0 if state.ac in (0, 1) else None
                result["portable"] = not bool(state.flags & 128) if state.flags != 255 else None
        except (AttributeError, OSError):
            pass
        return result
    if not IS_LINUX:
        return result
    chassis = _number(_root("/sys/class/dmi/id/chassis_type"))
    if chassis is not None:
        result["portable"] = chassis in {8, 9, 10, 14, 31, 32}
    ac, statuses = [], []
    for supply in _glob(_root("/sys/class/power_supply"), "*"):
        if _read(supply / "scope") == "Device":
            continue
        kind = _read(supply / "type")
        if kind == "Battery":
            statuses.append(_read(supply / "status"))
        elif kind in ("Mains", "USB", "USB_C", "USB_PD"):
            online = _number(supply / "online")
            if online in (0, 1):
                ac.append(bool(online))
    if ac:
        result["ac_online"] = any(ac)
        result["on_battery"] = not any(ac) if statuses else False
    elif "Discharging" in statuses:
        result["on_battery"] = True
    elif any(s in ("Charging", "Full", "Not charging") for s in statuses):
        result["on_battery"] = False
    if not statuses and result["portable"] is False:
        result["on_battery"] = False
    return result


def detect_package_manager() -> str | None:
    for mgr in ("pacman", "apt-get", "dnf", "zypper", "apk", "xbps-install", "emerge"):
        if shutil.which(mgr):
            return "apt" if mgr == "apt-get" else mgr
    return None


def detect_desktop() -> dict:
    if IS_WINDOWS:
        try:
            build = sys.getwindowsversion().build
        except AttributeError:
            build = None
        return {"os": "windows", "release": platform.release(), "session": "win32",
                "desktop": "windows", "build": build,
                "win11": build >= 22000 if build is not None else None}
    if IS_MAC:
        return {"os": "macos", "release": platform.mac_ver()[0], "session": "quartz",
                "desktop": "aqua"}
    distro = re.search(r'^PRETTY_NAME=(.*)$', _read(_root("/etc/os-release")), re.M)
    desktop = os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION", "unknown")
    session = os.environ.get("XDG_SESSION_TYPE") or ("wayland" if os.environ.get("WAYLAND_DISPLAY")
                                                    else "unknown")
    low = desktop.lower()
    compositor = next((v for keys, v in ((('kde', 'plasma'), 'kwin'), (('gnome',), 'mutter'),
                       (('sway',), 'sway'), (('hyprland',), 'hyprland'))
                       if any(k in low for k in keys)), None)
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    audio = None
    if runtime:
        if _exists(_root(runtime).joinpath("pipewire-0")):
            audio = "pipewire"
        elif _exists(_root(runtime).joinpath("pulse/native")):
            audio = "pulse"
    injection = {name: shutil.which(name) is not None
                 for name in ("wtype", "ydotool", "wl-copy", "xdotool")}
    injection["ydotoold_running"] = any(_read(p) == "ydotoold"
                                          for p in _glob(_root("/proc"), "[0-9]*/comm"))
    injection["uinput_writable"] = os.access(_root("/dev/uinput"), os.W_OK)
    ydo = injection["ydotool"] and injection["ydotoold_running"]
    # KWin does not implement wtype's virtual-keyboard protocol. A running
    # daemon can own uinput even when the current client cannot open it.
    injection["ready"] = bool(ydo or (session == "x11" and injection["xdotool"]) or
                              (session == "wayland" and compositor in ("sway", "hyprland")
                               and injection["wtype"]))
    injection["reason"] = ("Injection prerequisites present; focused-window test required"
                           if injection["ready"] else "No confirmed automatic typing route")
    return {"os": "linux", "distro": distro[1].strip('"') if distro else "",
            "release": platform.release(), "session": session, "desktop": desktop,
            "package_manager": detect_package_manager(), "compositor": compositor,
            "audio_server": audio, "injection": injection}


def runtime_providers() -> dict:
    """Explicit, potentially expensive probe. Library files are evidence, not load tests."""
    reports = []
    try:
        ort = importlib.import_module("onnxruntime")
        reports.append({"source": "onnxruntime.get_available_providers",
                        "providers": list(ort.get_available_providers())})
    except Exception:
        pass
    try:
        spec = importlib.util.find_spec("sherpa_onnx")
        directories = spec.submodule_search_locations if spec else []
        libs = []
        for directory in directories or []:
            libs.extend(str(p) for p in _glob(_root(directory), "**/*")
                        if p.is_file() and ("onnxruntime_providers_" in p.name.lower()
                                            or "directml" in p.name.lower()))
        reports.append({"source": "sherpa_onnx package libraries", "providers": sorted(libs)})
        if spec:
            reports.append({"source": "sherpa_onnx CPU runtime (bundled wheel)",
                            "providers": ["CPUExecutionProvider"]})
    except Exception:
        pass
    providers = set()
    for report in reports:
        if report["source"] != "sherpa_onnx package libraries":
            providers.update(report["providers"])
        else:
            for path in report["providers"]:
                filename = Path(path).name.lower()
                for token, provider in (("cuda", "CUDAExecutionProvider"),
                                        ("rocm", "ROCMExecutionProvider"),
                                        ("directml", "DmlExecutionProvider"),
                                        ("dml", "DmlExecutionProvider"),
                                        ("openvino", "OpenVINOExecutionProvider"),
                                        ("tensorrt", "TensorrtExecutionProvider")):
                    if token in filename:
                        providers.add(provider)
    return {"providers": sorted(providers), "sources": reports}


@dataclass
class Machine:
    cpu: Cpu
    ram_mb: int | None
    gpus: list[Gpu]
    system: dict
    available_ram_mb: int | None = None
    swap_total_mb: int | None = None
    power: dict = field(default_factory=dict)
    backends: dict = field(default_factory=dict)

    @property
    def best_gpu(self) -> Gpu | None:
        usable = [g for g in self.gpus if g.backend and (g.vram_mb or 0) >= 2000]
        return max(usable, key=lambda g: g.vram_mb or 0, default=None)

    @property
    def tier(self) -> str:
        """Minimal: <4 GiB available, <4 threads, or missing x86 AVX2.

        Low: <8 GiB total, <=4 physical cores, or battery. High: >=8
        physical cores and >=16 GiB total. Otherwise mid. Mid/high becomes
        gpu with a usable discrete >=8 GiB card. Unknown evidence is conservative.
        """
        c = self.cpu
        x86 = c.architecture in ("x86_64", "amd64", "i386", "i686", "x86")
        available = self.available_ram_mb if self.available_ram_mb is not None else self.ram_mb
        if (available is None or available < 4096 or c.logical_cores < 4 or
                (x86 and (c.flags is None or "avx2" not in c.flags))):
            return "minimal"
        if ((self.ram_mb or 0) < 8192 or (c.physical_cores or 0) <= 4 or
                self.power.get("on_battery") is True):
            return "low"
        if any(g.integrated is False and (g.vram_mb or 0) >= 8192 and g.backend
               for g in self.gpus):
            return "gpu"
        return "high" if (c.physical_cores or 0) >= 8 and (self.ram_mb or 0) >= 16384 else "mid"

    def capabilities(self) -> dict:
        """Flat, JSON-safe diagnostics with stable, descriptive keys."""
        result = {"tier": self.tier, "architecture": self.cpu.architecture,
                  "cpu_vendor": self.cpu.vendor, "cpu_flags": self.cpu.flags,
                  "physical_cores": self.cpu.physical_cores, "logical_cores": self.cpu.logical_cores,
                  "ram_mb": self.ram_mb, "available_ram_mb": self.available_ram_mb,
                  "swap_total_mb": self.swap_total_mb}
        result.update({f"power_{k}": v for k, v in self.power.items()})
        for key, value in self.system.items():
            if isinstance(value, dict):
                result.update({f"{key}_{k}": v for k, v in value.items()})
            else:
                result[key] = value
        for key, evidence in self.backends.items():
            result[key] = evidence["available"]
            result[f"{key}_reason"] = evidence["reason"]
        return result

    def summary(self) -> list[tuple[str, str]]:
        c = self.cpu
        highlights = [label for flag, label in (("avx2", "AVX2"), ("avx512_vnni", "AVX-512 VNNI"),
                      ("avx_vnni", "AVX VNNI"), ("amx_int8", "AMX INT8"), ("neon", "NEON"),
                      ("dotprod", "dotprod"), ("sve", "SVE")) if flag in (c.flags or [])]
        cores = f"{c.physical_cores or '?'} cores / {c.logical_cores} threads"
        if c.has_hybrid:
            cores += f" ({c.performance_core_count or '?'}P + {c.efficiency_core_count or '?'}E)"
        def gb(n):
            return f"{n / 1024:.1f} GB" if n is not None else "unknown"
        rows = [("Processor", c.name + (" — " + ", ".join(highlights) if highlights else "")),
                ("Cores", cores), ("Memory", f"{gb(self.ram_mb)} total, "
                 f"{gb(self.available_ram_mb)} available, {gb(self.swap_total_mb)} swap")]
        for g in self.gpus:
            kind = "integrated" if g.integrated else "discrete" if g.integrated is False else "type unknown"
            rows.append(("Graphics", f"{g.name} — {gb(g.vram_mb)}, {kind}, "
                         f"{g.driver or 'driver unknown'}, {g.backend or 'no usable backend'}"))
        if not self.gpus:
            rows.append(("Graphics", "no GPU detected"))
        battery = self.power.get("on_battery")
        rows.append(("Power", "battery" if battery else "AC" if battery is False else "unknown"))
        s = self.system
        rows.append(("System", f"{s.get('distro') or s.get('os', '?')} "
                     f"({s.get('session', '?')}, {s.get('desktop', '?')})"))
        rows.append(("Audio", s.get("audio_server") or "unknown"))
        rows.append(("Injection", s.get("injection", {}).get("reason", "unknown")))
        rows.append(("Tier", self.tier))
        return rows

    def to_dict(self) -> dict:
        return {**asdict(self), "tier": self.tier}


def detect() -> Machine:
    total, available, swap = _memory()
    gpus = detect_gpus()
    return Machine(detect_cpu(), total, gpus, detect_desktop(), available, swap,
                   detect_power(), compute_backends(gpus))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--providers", action="store_true")
    args = parser.parse_args(argv)
    machine = detect()
    providers = runtime_providers() if args.providers else None
    if args.json:
        data = machine.to_dict()
        if providers is not None:
            data["runtime_providers"] = providers
        print(json.dumps(data, indent=2))
    else:
        for key, value in machine.summary():
            print(f"  {key:18s} {value}")
        if providers is not None:
            print(json.dumps(providers, indent=2))


if __name__ == "__main__":
    main()
