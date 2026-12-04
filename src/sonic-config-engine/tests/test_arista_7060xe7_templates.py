import ast
import json
from pathlib import Path

import jinja2
import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]
SKU = ROOT / (
    "device/arista/x86_64-arista_7060xe7_64prs_mv3_l/"
    "Arista-7060XE7-64PRS-P128X2"
)
SKUS = [SKU]


@pytest.mark.parametrize("port_alias", ["port_list_mgmt", "port_list_lb"])
def test_arista_7060xe7_special_port_queue_buffers(port_alias):
    class SDKLoader(yaml.SafeLoader):
        def compose_document(self):
            # SDK YAML keeps anchors across document boundaries.
            self.get_event()
            node = self.compose_node(None, None)
            self.get_event()
            return node

    def fields(node):
        return {key.value: value for key, value in node.value}

    def port_ids(node):
        result = set()
        for item in node.value:
            if isinstance(item, yaml.SequenceNode):
                first, last = (int(value.value) for value in item.value)
                result.update(range(first, last + 1))
            else:
                result.add(int(item.value))
        return result

    config = SKU / "th6-a7060xe7-64prs.config.bcm"
    documents = list(yaml.compose_all(config.read_text(), Loader=SDKLoader))
    aliases = next(fields(fields(doc)["alias"]) for doc in documents
                   if "alias" in fields(doc))
    ports = port_ids(aliases[port_alias])
    queues = {(port, queue): {} for port in ports for queue in range(8)}
    for document in documents:
        root = fields(document)
        if "device" not in root:
            continue
        for device, table_node in root["device"].value:
            if device.value not in ("0", "*"):
                continue
            tables = fields(table_node)
            if "TM_THD_UC_Q" not in tables:
                continue
            for selector, values in tables["TM_THD_UC_Q"].value:
                selector = fields(selector)
                selected_ports = ports & port_ids(selector["PORT_ID"])
                selected_queues = port_ids(selector["TM_UC_Q_ID"])
                values = {key: value.value for key, value in fields(values).items()}
                for port in selected_ports:
                    for queue in selected_queues:
                        queues[port, queue].update(values)
    for key, limits in queues.items():
        assert limits["MIN_GUARANTEE_CELLS"] == "0", key
        assert limits["SHARED_LIMITS"] == "1", key
        assert limits["DYNAMIC_SHARED_LIMITS"] == "1", key
        assert limits["SHARED_LIMIT_DYNAMIC"] == "ALPHA_1", key


def read_ports(sku):
    rows = (sku / "port_config.ini").read_text().splitlines()
    columns = rows[0].lstrip("# ").split()
    return {
        values[0]: dict(zip(columns[1:], values[1:]))
        for row in rows[1:] if row.strip() and not row.startswith("#")
        for values in [row.split()]
    }


def load_json(text):
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            assert key not in result, "Duplicate rendered key: {}".format(key)
            result[key] = value
        return result

    return json.loads(text, object_pairs_hook=unique_keys)


def render(sku, template, data):
    paths = [str(sku), str(ROOT / "files/build_templates")]
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(paths), trim_blocks=True
    )
    source = ast.parse(
        (ROOT / "src/sonic-config-engine/sonic-cfggen").read_text()
    )
    sort_function = next(
        node for node in source.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "sort_by_port_index"
    )
    namespace = {}
    exec(compile(ast.Module(body=[sort_function], type_ignores=[]),
                 "sonic-cfggen", "exec"), namespace)
    env.filters["sort_by_port_index"] = namespace["sort_by_port_index"]
    env.globals["template_exists"] = (
        lambda name: any((Path(path) / name).is_file() for path in paths)
    )
    return load_json(env.get_template(template).render(**data))


def context(sku, role, neighbors):
    ports = read_ports(sku)
    data = {
        "PORT": ports,
        "DEVICE_METADATA": {
            "localhost": {"type": role, "hwsku": sku.name,
                          "asic_type": "broadcom"}
        },
        "asic_type": "broadcom",
    }
    active = {port for port, config in ports.items()
              if config["speed"] != "25000"}
    if neighbors != "all":
        active = set(sorted(active, key=lambda port: int(port[8:]))[:1])
        if neighbors == "empty":
            active = set()
        data["DEVICE_NEIGHBOR"] = {
            port: {"name": "peer", "port": "Ethernet0"} for port in active
        }
    return data, active


@pytest.mark.parametrize(
    "sku", SKUS, ids=lambda path: str(path.relative_to(ROOT))
)
@pytest.mark.parametrize("role", [
    "LeafRouter", "BackEndToRRouter", "SpineRouter", "FabricSpineRouter"
])
@pytest.mark.parametrize("neighbors", ["all", "partial", "empty"])
def test_arista_7060xe7_buffer_and_qos_bindings(sku, role, neighbors):
    data, active = context(sku, role, neighbors)
    buffers = render(sku, "buffers.json.j2", data)
    qos = render(sku, "qos.json.j2", data)
    profiles = buffers["BUFFER_PROFILE"]
    pools = buffers["BUFFER_POOL"]
    ports = data["PORT"]
    data_ports = {port for port, config in ports.items()
                  if config["speed"] != "25000"}
    assert len(data_ports) == 128
    assert len(ports) - len(data_ports) == 4
    assert set(buffers["CABLE_LENGTH"]["AZURE"]) == data_ports
    for port in data_ports:
        expected = "100m" if ports[port]["speed"] == "800000" else "5m"
        assert buffers["CABLE_LENGTH"]["AZURE"][port] == expected

    pg_bindings = buffers.get("BUFFER_PG", {})
    queue_bindings = buffers.get("BUFFER_QUEUE", {})
    assert set(pg_bindings) == {
        "{}|{}".format(port, pg) for port in active for pg in ("0", "3-4")
    }
    assert set(queue_bindings) == {
        "{}|{}".format(port, queues)
        for port in active for queues in ("0-2", "3-4", "5-7")
    }
    for port in active:
        name = pg_bindings[port + "|3-4"]["profile"]
        profile = profiles[name]
        assert profile["size"] == "9660"
        assert profile["xon"] == "0"
        assert profile["xon_offset"] == "3360"
        assert profile["dynamic_th"] == "0"
        assert profile["xoff"] == (
            "1728720" if ports[port]["speed"] == "800000" else "992880"
        )
    for binding in list(pg_bindings.values()) + list(queue_bindings.values()):
        assert binding["profile"] in profiles
    for profile in profiles.values():
        assert profile["pool"] in pools
    assert pools["ingress_lossless_pool"]["xoff"] == str(274384 * 420)
    envelope = (
        318690 + 274384 + len(data_ports) * (2 * 20 + 48) + 32 * 4 + 2 * 48
    ) * 420
    assert {int(pool["size"]) for pool in pools.values()} == {envelope}

    qos_ports = set(qos["PORT_QOS_MAP"]) - {"global"}
    assert qos_ports == active
    assert set(qos["QUEUE"]) == {
        "{}|{}".format(port, queue) for port in active for queue in range(8)
    }
    weights = {0: 10, 1: 10, 2: 10, 3: 20, 4: 10, 5: 10, 6: 70, 7: 10}
    for port in active:
        assert qos["PORT_QOS_MAP"][port]["pfc_enable"] == "3,4"
        for queue, weight in weights.items():
            binding = qos["QUEUE"]["{}|{}".format(port, queue)]
            scheduler = qos["SCHEDULER"][binding["scheduler"]]
            assert scheduler == {"type": "DWRR", "weight": str(weight)}
            assert ("wred_profile" in binding) == (queue in (3, 4))
            if queue in (3, 4):
                profile = qos["WRED_PROFILE"][binding["wred_profile"]]
                assert profile["ecn"] == "ecn_all"
                for color in ("green", "yellow", "red"):
                    assert profile[color + "_min_threshold"] == "131072"
                    assert profile[color + "_max_threshold"] == "262144"
                    assert profile[color + "_drop_probability"] == "5"


@pytest.mark.parametrize(
    "sku", SKUS, ids=lambda path: str(path.relative_to(ROOT))
)
def test_arista_7060xe7_lookup_and_qos_policy_parity(sku):
    data, _ = context(sku, "LeafRouter", "all")
    buffers = render(sku, "buffers.json.j2", data)
    for row in (sku / "pg_profile_lookup.ini").read_text().splitlines():
        if not row.strip() or row.startswith("#"):
            continue
        speed, cable, size, xon, xoff, alpha, offset = row.split()
        profile = buffers["BUFFER_PROFILE"][
            "pg_lossless_{}_{}_profile".format(speed, cable)
        ]
        assert [profile[key] for key in
                ("size", "xon", "xoff", "dynamic_th", "xon_offset")] == [
                    size, xon, xoff, alpha, offset
                ]
    legacy = ROOT / (
        "device/arista/x86_64-arista_7060x6_64pe_b/"
        "Arista-7060X6-64PE-B-O128"
    )
    reference = render(legacy, "qos.json.j2", data)
    current = render(sku, "qos.json.j2", data)
    for table in ("DSCP_TO_TC_MAP", "TC_TO_PRIORITY_GROUP_MAP",
                  "TC_TO_QUEUE_MAP", "MAP_PFC_PRIORITY_TO_QUEUE",
                  "SCHEDULER", "WRED_PROFILE"):
        assert current[table] == reference[table]
