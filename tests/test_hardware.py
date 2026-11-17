from voxd.hardware import Cpu, Machine


def test_tier_rules():
    cpu = Cpu('test', 8, 16, architecture='x86_64', isa=['avx2'])
    machine = Machine(cpu, 16384, [], {}, available_ram_mb=12000)
    assert machine.tier == 'high'
    assert machine.capabilities()['tier'] == 'high'


def test_battery_metadata_serializes():
    machine = Machine(Cpu('test', 2, 4), 4096, [], {'power': 'battery'}, available_ram_mb=1024)
    assert machine.tier == 'minimal'
    assert machine.to_dict()['system']['power'] == 'battery'
