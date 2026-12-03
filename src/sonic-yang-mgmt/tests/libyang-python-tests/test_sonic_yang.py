import sys
import os
import pytest
import sonic_yang as sy
import json
import glob
import logging
from ijson import items as ijson_itmes

test_path = os.path.dirname(os.path.abspath(__file__))
modules_path = os.path.dirname(test_path)
sys.path.insert(0, modules_path)

logging.basicConfig(level=logging.DEBUG)
log = logging.getLogger("YANG-TEST")
log.setLevel(logging.INFO)
log.addHandler(logging.NullHandler())

def _load_test_data():
    test_file = "./tests/libyang-python-tests/test_SonicYang.json"
    with open(test_file) as data_file:
        return json.load(data_file)

def _create_yang_s(data):
    """Create a SonicYang instance with schemas and data loaded."""
    yang_dir = str(data['yang_dir'])
    yang_files = glob.glob(yang_dir+"/*.yang")
    data_file = str(data['data_file'])
    yang_s = sy.SonicYang(yang_dir)
    yang_s._load_data_model(yang_dir, yang_files, [data_file])
    yang_s.validate_data_tree()
    return yang_s


class Test_SonicYang_Loading(object):
    """Tests that verify the loading, merging, and validation pipeline.

    These tests exercise the progressive loading process and share a single
    SonicYang instance across the class (class-scoped fixture).
    """

    @pytest.fixture(autouse=True, scope='class')
    def data(self):
        return _load_test_data()

    @pytest.fixture(autouse=True, scope='class')
    def yang_s(self, data):
        yang_dir = str(data['yang_dir'])
        yang_s = sy.SonicYang(yang_dir)
        return yang_s

    def load_yang_model_file(self, yang_s, yang_dir, yang_file, module_name):
        yfile = yang_dir + yang_file
        try:
            yang_s._load_schema_module(str(yfile))
        except Exception as e:
            print(e)
            raise

    #test load and get yang module
    def test_load_yang_model_files(self, data, yang_s):
        yang_dir = data['yang_dir']
        for module in data['modules']:
            file = str(module['file'])
            module = str(module['module'])

            self.load_yang_model_file(yang_s, yang_dir, file, module)
            assert yang_s._get_module(module) is not None

    #test load non-exist yang module file
    def test_load_invalid_model_files(self, data, yang_s):
        yang_dir = data['yang_dir']
        file = "invalid.yang"
        module = "invalid"

        with pytest.raises(Exception):
             assert self.load_yang_model_file(yang_s, yang_dir, file, module)

    # test load_module_str_name on test-acl.yang
    def test_load_module_str_name(self, data, yang_s):
        yang_dir = data['yang_dir']

        try:
            with open(f'{yang_dir}/test-acl.yang', 'r') as f:
                content = f.read()

            name = yang_s.load_module_str_name(content)
        except Exception as e:
            print(e)
            raise

        assert name == "test-acl"

    #test load yang modules in directory
    def test_load_yang_model_dir(self, data, yang_s):
        yang_dir = data['yang_dir']
        yang_s._load_schema_modules(str(yang_dir))

        for module_name in data['modules']:
            assert yang_s._get_module(str(module_name['module'])) is not None

    #test load yang modules and data files
    def test_load_yang_model_data(self, data, yang_s):
        yang_dir = str(data['yang_dir'])
        yang_files = glob.glob(yang_dir+"/*.yang")
        data_file = str(data['data_file'])
        data_merge_file = str(data['data_merge_file'])

        data_files = []
        data_files.append(data_file)
        data_files.append(data_merge_file)
        print(yang_files)
        yang_s._load_data_model(yang_dir, yang_files, data_files)

        #validate the data tree from data_merge_file is loaded
        for node in data['merged_nodes']:
            xpath = str(node['xpath'])
            value = str(node['value'])
            val = yang_s._find_data_node_value(xpath)
            assert str(val) == str(value)

    #test load data file
    def test_load_data_file(self, data, yang_s):
        data_file = str(data['data_file'])
        yang_s._load_data_file(data_file)

    #test_validate_data_tree():
    def test_validate_data_tree(self, data, yang_s):
        yang_s.validate_data_tree()

    #test merge data tree
    def test_merge_data_tree(self, data, yang_s):
        data_merge_file = data['data_merge_file']
        yang_s._merge_data(data_merge_file)


class Test_SonicYang_UsesResolution(object):
    """Black-box test that grouping/uses-supplied nodes appear in the compiled
    schema tree at every use site.

    libyang3 resolves uses/grouping/nested-uses/uses-in-notification when it
    compiles each schema, so this test exercises the user-facing property by
    asking the libyang context to resolve the xpath of the using list and
    confirming all expected children (native, grouping-supplied, and
    nested-grouping-supplied) are present. Intentionally does not reach into
    any sonic_yang internals — those are an implementation detail of how
    we walk the compiled schema.
    """

    @pytest.fixture(autouse=True, scope='class')
    def yang_s(self):
        data = _load_test_data()
        yang_dir = str(data['yang_dir'])
        yang_s = sy.SonicYang(yang_dir)
        yang_s.loadYangModel()
        return yang_s

    def test_grouping_supplied_nodes_in_compiled_tree(self, yang_s):
        list_xpath = "/test-grouping:test-grouping/TEST_GROUPING_TABLE/TEST_GROUPING_LIST"
        snodes = list(yang_s.ctx.find_path(list_xpath))
        assert len(snodes) == 1, f"could not resolve {list_xpath}: {snodes}"
        list_snode = snodes[0]

        child_names = {c.name() for c in list_snode.children()}
        # Native child (the list key)
        assert 'name' in child_names
        # Inlined from `uses group-with-container`
        assert 'settings' in child_names
        # Inlined from `uses group-with-list`
        assert 'member' in child_names
        # Inlined transitively via `uses nested-uses-group` → `uses simple-fields`
        assert 'description' in child_names
        # Native leaf inside the nested grouping
        assert 'extra' in child_names

class Test_SonicYang_ConfigFalse(object):
    """Tests for config-false classification.

    Verifies that modules are correctly classified into configFalseModules or confDbYangMap for different scenarios.
    """

    CF_MIXED = 'test-config-mixed'
    CF_CONFIGFALSE = 'test-configfalse-only'
    CF_NORMAL = 'test-normal-config'
    CF_OVERLAP = 'test-overlap-configfalse'
    CF_LEAF = 'test-configfalse-leaf'
    CF_LIST = 'test-configfalse-list'
    CF_COMBINED = 'test-cfgfalse-container-cfg-list'

    @pytest.fixture(autouse=True, scope='class')
    def yang_s(self):
        data = _load_test_data()
        yang_dir = str(data['yang_dir'])
        yang_s = sy.SonicYang(yang_dir)
        yang_s.loadYangModel()
        return yang_s

    def test_config_mixed(self, yang_s):
        """some children config-true, some config-false -> module not in configFalseModules, only config-true table in confDbYangMap."""
        assert self.CF_MIXED not in yang_s.configFalseModules
        assert 'TEST_CONFIG_MIXED_CFG' in yang_s.confDbYangMap
        assert yang_s.confDbYangMap['TEST_CONFIG_MIXED_CFG']['module'] == self.CF_MIXED
        assert 'TEST_CONFIG_MIXED_INFO' not in yang_s.confDbYangMap

    def test_configfalse_only(self, yang_s):
        """all children config-false -> module in configFalseModules, not in confDbYangMap."""
        assert self.CF_CONFIGFALSE in yang_s.configFalseModules
        assert 'TEST_CONFIGFALSE_ONLY_STATE1' not in yang_s.confDbYangMap
        assert 'TEST_CONFIGFALSE_ONLY_STATE2' not in yang_s.confDbYangMap

    def test_normal_config(self, yang_s):
        """top container is default config, all children config-true -> module not in configFalseModules, all tables in confDbYangMap."""
        assert self.CF_NORMAL not in yang_s.configFalseModules
        assert 'TEST_NORMAL_CONFIG' in yang_s.confDbYangMap
        assert yang_s.confDbYangMap['TEST_NORMAL_CONFIG']['module'] == self.CF_NORMAL

    def test_overlap_config(self, yang_s):
        """top container with config false -> module in configFalseModules, not in confDbYangMap."""
        assert self.CF_OVERLAP in yang_s.configFalseModules
        assert 'TEST_OVERLAP_CONFIGFALSE' not in yang_s.confDbYangMap

    def test_configfalse_leaf(self, yang_s):
        """top container with config-false only contains leaf node -> module in configFalseModules."""
        assert self.CF_LEAF in yang_s.configFalseModules

    def test_configfalse_list(self, yang_s):
        """top container with config-false only contains list node -> module in configFalseModules."""
        assert self.CF_LIST in yang_s.configFalseModules

    def test_combined_config(self, yang_s):
        """top container with both config-true and config-false children -> module not in configFalseModules, not in confDbYangMap."""
        assert self.CF_COMBINED not in yang_s.configFalseModules
        assert 'TEST_NONCONFIG' not in yang_s.confDbYangMap

    def test_validate_config_false_mechanism(self, yang_s):
        """
        Validates the non-config module filter formula
        (NON_CONFIG_MODULES | configFalseModules) & yangFiles
        with overlap scenarios using test YANG models.
        """
        yangFilesSet = set(yang_s.yangFiles)
        BASE_NON_CONFIG_MODULES = {
            'test-port', 'test-acl', 'test-vlan', 'test-interface', 'test-head',
            'test-portchannel', 'test-grouping', 'test-yang-structure', 'test-cfgfalse-container-cfg-list',
        }

        # ConfigModules: test-normal-config, test-configfalse-only.yang
        configData = {
            "TEST_CONFIG_MIXED_CFG": {
                "item1": {
                    "name": "item1",
                    "value": "val1",
                },
            },
            "TEST_NORMAL_CONFIG": {
                "item1": {
                    "name": "item1",
                    "value": "val1",
                },
            },
        }

        # testNonConfigModules includes test-overlap-configfalse.yang (also in configFalseModules)
        testNonConfigModules = BASE_NON_CONFIG_MODULES | {self.CF_OVERLAP}
        yang_s.loadData(dict(configData))

        testNonConfigModules = (testNonConfigModules | yang_s.configFalseModules) & yangFilesSet
        assert len(yang_s.xlateJson) == len(yang_s.yangFiles) - len(testNonConfigModules)
        yang_s.validate_data_tree()

class Test_SonicYang(object):
    """Tests that query or manipulate an already-loaded data tree.

    Each test gets a fresh SonicYang instance with schemas loaded and
    config_data.json parsed and validated (function-scoped fixture).
    """

    @pytest.fixture(autouse=True, scope='class')
    def data(self):
        return _load_test_data()

    @pytest.fixture(autouse=True)
    def yang_s(self, data):
        return _create_yang_s(data)

    def jsonTestParser(self, file):
        """
        Open the json test file
        """
        with open(file) as data_file:
            data = json.load(data_file)
        return data

    """
        Get the JSON input based on func name
        and return jsonInput
    """
    def readIjsonInput(self, yang_test_file, test):
        try:
            # load test specific Dictionary, using Key = func
            # this is to avoid loading very large JSON in memory
            print(" Read JSON Section: " + test)
            jInput = ""
            with open(yang_test_file, 'rb') as f:
                jInst = ijson_itmes(f, test)
                for it in jInst:
                    jInput = jInput + json.dumps(it)
        except Exception as e:
            print("Reading Ijson failed")
            raise(e)
        return jInput

    #test find node
    def test_find_node(self, data, yang_s):
        for node in data['data_nodes']:
            expected = node['valid']
            xpath = str(node['xpath'])
            dnode = yang_s._find_data_node(xpath)

            if(expected == "True"):
                 assert dnode is not None
                 assert dnode.path() == xpath
            else:
                 assert dnode is None

    #test add node
    def test_add_node(self, data, yang_s):
        for node in data['new_nodes']:
            xpath = str(node['xpath'])
            value = node['value']
            yang_s._add_data_node(xpath, str(value))

            data_node = yang_s._find_data_node(xpath)
            assert data_node is not None

    #test find node value
    def test_find_data_node_value(self, data, yang_s):
       for node in data['node_values']:
            xpath = str(node['xpath'])
            value = str(node['value'])
            print(xpath)
            print(value)
            val = yang_s._find_data_node_value(xpath)
            assert str(val) == str(value)

    #test delete data node
    def test_delete_node(self, data, yang_s):
        for node in data['delete_nodes']:
            xpath = str(node['xpath'])
            rv = yang_s._deleteNode(xpath)
            assert rv == node['valid']

    #test set node's value
    def test_set_datanode_value(self, data, yang_s):
        for node in data['set_nodes']:
            xpath = str(node['xpath'])
            value = node['value']
            yang_s._set_data_node_value(xpath, value)

            val = yang_s._find_data_node_value(xpath)
            assert str(val) == str(value)

    #test list of members
    def test_find_members(self, yang_s, data):
        for node in data['members']:
            members = node['members']
            xpath = str(node['xpath'])
            list = yang_s._find_data_nodes(xpath)
            assert list.sort() == members.sort()

    #get parent xpath
    def test_get_parent_data_xpath(self, yang_s, data):
        for node in data['parents']:
            xpath = str(node['xpath'])
            expected_xpath = str(node['parent'])
            path = yang_s._get_parent_data_xpath(xpath)
            assert path == expected_xpath

    #test find_data_node_schema_xpath
    def test_find_data_node_schema_xpath(self, yang_s, data):
        for node in data['schema_nodes']:
            xpath = str(node['xpath'])
            schema_xpath = str(node['value'])
            path = yang_s._find_data_node_schema_xpath(xpath)
            assert path == schema_xpath

    #test data dependencies
    def test_find_data_dependencies(self, yang_s, data):
        for node in data['dependencies']:
            xpath = str(node['xpath'])
            list = node['dependencies']
            depend = yang_s.find_data_dependencies(xpath)
            assert set(depend) == set(list)

    #test data dependencies
    def test_find_schema_dependencies(self, yang_s, data):
        for node in data['schema_dependencies']:
            xpath = str(node['xpath'])
            list = node['schema_dependencies']
            depend = yang_s.find_schema_dependencies(xpath)
            assert set(depend) == set(list)

    #test get module prefix
    def test_get_module_prefix(self, yang_s, data):
        for node in data['prefix']:
            xpath = str(node['module_name'])
            expected = node['module_prefix']
            prefix = yang_s._get_module_prefix(xpath)
            assert expected == prefix

    #test get data type
    def test_get_data_type(self, yang_s, data):
        for node in data['data_type']:
            xpath = str(node['xpath'])
            expected = node['data_type']
            data_type = yang_s._get_data_type(xpath)
            assert expected == data_type

    def test_get_leafref_type(self, yang_s, data):
        for node in data['leafref_type']:
            xpath = str(node['xpath'])
            expected = node['data_type']
            data_type = yang_s._get_leafref_type(xpath)
            assert expected == data_type

    def test_get_leafref_path(self, yang_s, data):
        for node in data['leafref_path']:
            xpath = str(node['xpath'])
            expected_path = node['leafref_path']
            path = yang_s._get_leafref_path(xpath)
            assert expected_path == path

    def test_get_leafref_type_schema(self, yang_s, data):
        for node in data['leafref_type_schema']:
            xpath = str(node['xpath'])
            expected = node['data_type']
            data_type = yang_s._get_leafref_type_schema(xpath)
            assert expected == data_type

    def test_configdb_path_to_xpath(self, yang_s, data):
        yang_s.loadYangModel()
        for node in data['configdb_path_to_xpath']:
            configdb_path = str(node['configdb_path'])
            schema_xpath = bool(node['schema_xpath'])
            expected = node['xpath']
            received = yang_s.configdb_path_to_xpath(configdb_path, schema_xpath=schema_xpath)
            assert received == expected

    def test_xpath_to_configdb_path(self, yang_s, data):
        yang_s.loadYangModel()
        for node in data['xpath_to_configdb_path']:
            xpath = str(node['xpath'])
            expected = node['configdb_path']
            received = yang_s.xpath_to_configdb_path(xpath)
            assert received == expected

    def test_configdb_path_split(self, yang_s, data):
        def check(path, tokens):
            expected=tokens
            actual=yang_s.configdb_path_split(path)
            assert expected == actual

        check("", [])
        check("/", [])
        check("/token", ["token"])
        check("/more/than/one/token", ["more", "than", "one", "token"])
        check("/has/numbers/0/and/symbols/^", ["has", "numbers", "0", "and", "symbols", "^"])
        check("/~0/this/is/telda", ["~", "this", "is", "telda"])
        check("/~1/this/is/forward-slash", ["/", "this", "is", "forward-slash"])
        check("/\\\\/no-escaping", ["\\\\", "no-escaping"])
        check("////empty/tokens/are/ok", ["", "", "", "empty", "tokens", "are", "ok"])

    def configdb_path_join(self, yang_s, data):
        def check(tokens, path):
            expected=path
            actual=yang_s.configdb_path_join(tokens)
            assert expected == actual

        check([], "/",)
        check([""], "/",)
        check(["token"], "/token")
        check(["more", "than", "one", "token"], "/more/than/one/token")
        check(["has", "numbers", "0", "and", "symbols", "^"], "/has/numbers/0/and/symbols/^")
        check(["~", "this", "is", "telda"], "/~0/this/is/telda")
        check(["/", "this", "is", "forward-slash"], "/~1/this/is/forward-slash")
        check(["\\\\", "no-escaping"], "/\\\\/no-escaping")
        check(["", "", "", "empty", "tokens", "are", "ok"], "////empty/tokens/are/ok")
        check(["~token", "telda-not-followed-by-0-or-1"], "/~0token/telda-not-followed-by-0-or-1")

    """
    This is helper function to load YANG models for tests cases, which works
    on Real SONiC Yang models. Mainly tests  for translation and reverse
    translation.
    """
    @pytest.fixture(autouse=True, scope='class')
    def sonic_yang_data(self):
        sonic_yang_dir = os.environ.get("SONIC_TEST_YANG_MODELS", "/usr/local/yang-models/")
        sonic_yang_test_file = os.environ.get(
            "SONIC_TEST_YANG_CONFIG", "../sonic-yang-models/tests/files/sample_config_db.json")

        syc = sy.SonicYang(sonic_yang_dir)
        syc.loadYangModel()

        sonic_yang_data = dict()
        sonic_yang_data['yang_dir'] = sonic_yang_dir
        sonic_yang_data['test_file'] = sonic_yang_test_file
        sonic_yang_data['syc'] = syc

        return sonic_yang_data

    def test_get_create_only_fields_direct_and_refine(self):
        """Pin create-only discovery for a direct leaf and refine-carried annotations.

        Fourteen of the shipping create-only patterns come from refine on uses
        sites; if libyang stopped copying refine extension instances onto the
        refined node, those would silently drop. A direct leaf annotation
        covers the non-refine path. Both must appear in get_create_only_fields().
        """
        data = _load_test_data()
        yang_s = sy.SonicYang(str(data['yang_dir']))
        yang_s.loadYangModel()
        patterns = yang_s.get_create_only_fields()
        # Direct ext:create-only on PORT/lanes in test-port.yang
        assert ["PORT", "*", "lanes"] in patterns
        # refine create-only on nested leaf (nested-uses-group → simple-fields)
        assert ["TEST_GROUPING_TABLE", "*", "description"] in patterns
        # refine create-only on a leaf nested-uses-group declares itself
        # (matches shipping BGP refine placement)
        assert ["TEST_GROUPING_TABLE", "*", "extra"] in patterns
        # Cached on second call
        assert yang_s.get_create_only_fields() is patterns

    def test_get_create_only_fields_matches_expected_set(self, sonic_yang_data):
        """Pin the shipping create-only pattern set produced by the schema walk.

        CreateOnlyFilter unions discovery with a historical floor, but a partial
        YANG result still means the producer drifted. This asserts the walk on
        the installed models returns exactly the annotated set (26 patterns).
        """
        syc = sonic_yang_data['syc']

        # Golden counterpart of sonic-utilities CreateOnlyFilter's
        # _CREATE_ONLY_FIELDS_FALLBACK; update this when adding an annotation.
        expected = [
            ["PORT", "*", "lanes"],
            ["LOOPBACK_INTERFACE", "*", "vrf_name"],
            ["BGP_NEIGHBOR", "*", "asn"],
            ["BGP_NEIGHBOR", "*", "holdtime"],
            ["BGP_NEIGHBOR", "*", "keepalive"],
            ["BGP_NEIGHBOR", "*", "local_addr"],
            ["BGP_NEIGHBOR", "*", "name"],
            ["BGP_NEIGHBOR", "*", "nhopself"],
            ["BGP_NEIGHBOR", "*", "rrclient"],
            ["BGP_PEER_RANGE", "*", "*"],
            ["BGP_SENTINELS", "*", "*"],
            ["BGP_MONITORS", "*", "asn"],
            ["BGP_MONITORS", "*", "holdtime"],
            ["BGP_MONITORS", "*", "keepalive"],
            ["BGP_MONITORS", "*", "local_addr"],
            ["BGP_MONITORS", "*", "name"],
            ["BGP_MONITORS", "*", "nhopself"],
            ["BGP_MONITORS", "*", "rrclient"],
            ["MIRROR_SESSION", "*", "*"],
            ["SCHEDULER", "*", "type"],
            ["SCHEDULER", "*", "weight"],
            ["SCHEDULER", "*", "meter_type"],
            ["SCHEDULER", "*", "cir"],
            ["SCHEDULER", "*", "cbs"],
            ["SCHEDULER", "*", "pir"],
            ["SCHEDULER", "*", "pbs"],
        ]
        actual = syc.get_create_only_fields()
        assert sorted(tuple(p) for p in actual) == sorted(tuple(p) for p in expected)
        # Sibling tables that share the BGP groupings must stay unannotated.
        tables = {p[0] for p in actual}
        assert "BGP_PEER_GROUP" not in tables
        assert "BGP_INTERNAL_NEIGHBOR" not in tables
        assert "BGP_VOQ_CHASSIS_NEIGHBOR" not in tables

    def test_validate_yang_models(self, sonic_yang_data):
        '''
        In this test, we validate yang models
        a.) by converting the config as per RFC 7951 using YANG Models,
        b.) by creating data tree using new YANG models and
        c.) by validating config against YANG models.
        Successful execution of these steps can be treated as
        validation of new Yang models.
        '''
        test_file = sonic_yang_data['test_file']
        syc = sonic_yang_data['syc']
        # YANG modules that do not map directly to Config DB tables.
        # Helper/type modules:
        #   sonic-extension, sonic-types, sonic-bgp-common, sonic-event, sonic-alarm, sonic-platform-node
        # Event YANG modules (collected dynamically):
        #   sonic-events-*  (e.g. sonic-events-bgp, sonic-events-host, ...)
        # If any more such helper yang modules are added, update this set.
        NON_CONFIG_MODULES = {
            'sonic-extension', 'sonic-types', 'sonic-bgp-common',
            'sonic-event', 'sonic-alarm', 'sonic-platform-node'
        }
        EVENT_MODULES = { m for m in syc.yangFiles if 'sonic-events' in m }
        NON_CONFIG_MODULES |= EVENT_MODULES
        # read config
        jIn = self.readIjsonInput(test_file, 'SAMPLE_CONFIG_DB_JSON')
        jIn = json.loads(jIn)
        numTables = len(jIn)
        # load config and create Data tree
        syc.loadData(jIn)
        # check all tables are loaded and config related to all Yang Models is
        # loaded in Data tree.
        assert len(syc.jIn) == numTables
        print("{}:{}".format(len(syc.xlateJson), len(syc.yangFiles)))
        # Union of non-config modules and config-false modules
        nonConfigModules = (NON_CONFIG_MODULES | syc.configFalseModules) & set(syc.yangFiles)
        assert len(syc.xlateJson) == len(syc.yangFiles) - len(nonConfigModules)
        # Validate data tree
        validTree = False
        try:
            syc.validate_data_tree()
            validTree = True
        except Exception as e:
            pass
        assert validTree == True

        return

    def test_xlate_rev_xlate(self, sonic_yang_data):
        # In this test, xlation and revXlation is tested with latest Sonic
        # YANG model.
        test_file = sonic_yang_data['test_file']
        syc = sonic_yang_data['syc']

        jIn = self.readIjsonInput(test_file, 'SAMPLE_CONFIG_DB_JSON')
        jIn = json.loads(jIn)
        numTables = len(jIn)

        syc.loadData(jIn)
        # check all tables are loaded and no tables is without Yang Models
        assert len(syc.jIn) == numTables
        assert len(syc.tablesWithOutYang) == 0

        syc.getData()

        if syc.jIn and syc.jIn == syc.revXlateJson:
            print("Xlate and Rev Xlate Passed")
        else:
            print("Xlate and Rev Xlate failed")
            # print for better debugging, in case of failure.
            from jsondiff import diff
            print(diff(syc.jIn, syc.revXlateJson, syntax='symmetric'))
            raise Exception("Xlate and Rev Xlate failed")

        return

    @pytest.fixture
    def dhcp_match_config(self):
        return {
            "VLAN": {
                "Vlan100": {"vlanid": "100"},
            },
            "DHCP_SERVER_IPV4": {
                "Vlan100": {
                    "mode": "PORT",
                    "lease_time": "900",
                    "netmask": "255.255.255.0",
                    "state": "enabled",
                },
            },
            "DHCP_SERVER_IPV4_MATCH": {
                "vendor": {"type": "option60", "value": " MAIA A "},
            },
            "DHCP_SERVER_IPV4_BINDING": {
                "Vlan100|b1": {"matches": ["vendor"], "ips": ["192.0.2.20"]},
            },
        }

    @pytest.fixture
    def recovery_yang(self, sonic_yang_data):
        syc = sy.SonicYang(sonic_yang_data["yang_dir"])
        syc.loadYangModel()
        return syc

    @pytest.mark.parametrize("config", [
        pytest.param({"PORT": {"Ethernet0|extra": {}}}, id="port-key"),
        pytest.param({"PORT": {"Ethernet0": {"unknown-leaf": "bad"}}}, id="port-field"),
        pytest.param(
            {"DHCP_SERVER_IPV4_MATCH": {"vendor|extra": {"type": "option60", "value": "MAIA"}}},
            id="match-key",
        ),
    ])
    def test_translation_error_clears_element_path(self, recovery_yang, config):
        with pytest.raises(sy.SonicYangException, match="All Keys are not parsed"):
            recovery_yang.loadData(config)

        assert recovery_yang.elementPath == []
        assert recovery_yang.root is None

    @pytest.mark.parametrize("table,error", [
        ("DHCP_SERVER_IPV4_MATCH", "Match condition name must not have"),
        ("DHCP_SERVER_IPV4_BINDING", "DHCP binding name must not have"),
    ])
    @pytest.mark.parametrize("leading", [True, False], ids=["leading", "trailing"])
    def test_dhcp_key_rejected_after_translation_error(
            self, recovery_yang, dhcp_match_config, table, error, leading):
        with pytest.raises(sy.SonicYangException, match="All Keys are not parsed"):
            recovery_yang.loadData({"PORT": {"Ethernet0|extra": {}}})

        old_key = next(iter(dhcp_match_config[table]))
        prefix, _, name = old_key.rpartition("|")
        name = " " + name if leading else name + " "
        key = prefix + "|" + name if prefix else name
        config = {table: {key: dhcp_match_config[table][old_key]}}
        if table == "DHCP_SERVER_IPV4_BINDING":
            config.update({key: value for key, value in dhcp_match_config.items() if key != table})

        with pytest.raises(sy.SonicYangException, match=error):
            recovery_yang.loadData(config)

        assert recovery_yang.elementPath == []
        assert recovery_yang.root is None

    @pytest.mark.parametrize("failed_table", ["PORT", "DHCP_SERVER_IPV4_MATCH"])
    @pytest.mark.parametrize("first_table", ["PORT", "DHCP_SERVER_IPV4_MATCH", "DHCP_SERVER_IPV4_BINDING"])
    def test_valid_config_after_translation_error(
            self, recovery_yang, dhcp_match_config, failed_table, first_table):
        invalid_key = "Ethernet0|extra" if failed_table == "PORT" else "vendor|extra"
        with pytest.raises(sy.SonicYangException, match="All Keys are not parsed"):
            recovery_yang.loadData({failed_table: {invalid_key: {}}})

        port = {"lanes": "0", "speed": "1000"}
        expected = dict(dhcp_match_config, PORT={"Ethernet0": port})
        config = dict(dhcp_match_config, PORT={" Ethernet0 ": dict(port)})
        first = config.pop(first_table)
        config = {first_table: first, **config}

        recovery_yang.loadData(config)
        recovery_yang.validate_data_tree()
        assert recovery_yang.getData() == expected
        assert recovery_yang.elementPath == []

    def test_load_after_reverse_translation_error(self, recovery_yang):
        invalid_yang = {
            "sonic-dhcp-server-ipv4:sonic-dhcp-server-ipv4": {
                "DHCP_SERVER_IPV4_MATCH": {
                    "DHCP_SERVER_IPV4_MATCH_LIST": [{"type": "option60", "value": "MAIA"}],
                },
            },
        }
        with pytest.raises(Exception, match="key name not found in entry"):
            recovery_yang.XlateYangToConfigDB(invalid_yang)

        port = {"lanes": "0", "speed": "1000"}
        recovery_yang.loadData({"PORT": {" Ethernet0 ": port}})
        recovery_yang.validate_data_tree()
        assert recovery_yang.getData() == {"PORT": {"Ethernet0": port}}
        assert recovery_yang.elementPath == []

    @pytest.mark.parametrize("table,field,error", [
        ("DHCP_SERVER_IPV4_MATCH", "name", "Match condition name must not have"),
        ("DHCP_SERVER_IPV4_BINDING", "binding", "DHCP binding name must not have"),
    ])
    @pytest.mark.parametrize("whitespace", [
        pytest.param(" ", id="space"),
        pytest.param("\t", id="tab"),
        pytest.param("\u00a0", id="NBSP"),
        pytest.param("\u2003", id="em-space"),
    ])
    @pytest.mark.parametrize("leading", [True, False], ids=["leading", "trailing"])
    def test_dhcp_match_reject_key_whitespace(
            self, sonic_yang_data, dhcp_match_config, table, field, error, whitespace, leading):
        config = dhcp_match_config
        old_key = next(iter(config[table]))
        prefix, _, name = old_key.rpartition("|")
        name = whitespace + name if leading else name + whitespace
        key = prefix + "|" + name if prefix else name
        config[table][key] = config[table].pop(old_key)
        if field == "name":
            config["DHCP_SERVER_IPV4_BINDING"]["Vlan100|b1"]["matches"] = [name]

        syc = sonic_yang_data["syc"]
        with pytest.raises(sy.SonicYangException, match=error):
            syc.loadData(config)

    def test_dhcp_match_reject_key_collision(self, sonic_yang_data, dhcp_match_config):
        bindings = dhcp_match_config["DHCP_SERVER_IPV4_BINDING"]
        bindings["Vlan100|b1 "] = dict(bindings["Vlan100|b1"])
        with pytest.raises(sy.SonicYangException, match="DHCP binding name must not have"):
            sonic_yang_data["syc"].loadData(dhcp_match_config)

    @pytest.mark.parametrize("match_name,binding_name", [
        ("v", "b"),
        ("vendor a", "binding a"),
        ("vendor  a", "binding  a"),
        ("rack-1.vendor_a:x", "rack-1.binding_a:x,1"),
    ])
    def test_dhcp_match_configdb_roundtrip(
            self, sonic_yang_data, dhcp_match_config, match_name, binding_name):
        config = dhcp_match_config
        matches = config["DHCP_SERVER_IPV4_MATCH"]
        matches[match_name] = matches.pop("vendor")
        bindings = config["DHCP_SERVER_IPV4_BINDING"]
        bindings["Vlan100|" + binding_name] = bindings.pop("Vlan100|b1")
        bindings["Vlan100|" + binding_name]["matches"] = [match_name]
        syc = sonic_yang_data["syc"]

        syc.loadData(config)
        syc.validate_data_tree()
        assert syc.getData() == config
        assert not syc.tablesWithOutYang

    def test_table_with_no_yang(self, sonic_yang_data):
        # in this test, tables with no YANG models must be stored seperately
        # by this library.
        test_file = sonic_yang_data['test_file']
        syc = sonic_yang_data['syc']

        jIn = self.readIjsonInput(test_file, 'SAMPLE_CONFIG_DB_UNKNOWN')

        syc.loadData(json.loads(jIn))

        ty = syc.tablesWithOutYang

        assert (len(ty) and "UNKNOWN_TABLE" in ty)

        return

    def test_special_json_with_yang(self, sonic_yang_data):
        # in this test, we validate unusual json config and check if
        # loadData works successfully
        test_file = sonic_yang_data['test_file']
        syc = sonic_yang_data['syc']

        # read config
        jIn = self.readIjsonInput(test_file, 'SAMPLE_CONFIG_DB_SPECIAL_CASE')
        jIn = json.loads(jIn)

        # load config and create Data tree
        syc.loadData(jIn)

        return

    def test_empty_leaflist_collapses_to_empty(self, sonic_yang_data):
        # Regression test for empty leaf-list handling in _findYangTypedValue.
        # CONFIG DB stores an empty leaf-list as `field@ = ""`, which the Python
        # ConfigDBConnector deserialises to a single empty-string element
        # (['']). This is the CONFIG DB representation of "no elements", not a
        # real element. libyang1 tolerated it; libyang3 validates the '' against
        # the element's type pattern (e.g. the ip-prefix pattern of
        # BGP_ALLOWED_PREFIXES) and rejects the whole config, breaking
        # `config apply-patch` / `config rollback`. The translation must treat
        # [''] as an empty leaf-list ([]), which libyang3 accepts.
        syc = sonic_yang_data['syc']
        config = {
            "BGP_ALLOWED_PREFIXES": {
                "DEPLOYMENT_ID|0": {
                    "prefixes_v4": [""],
                    "prefixes_v6": ["fc00:f0::/64"],
                }
            }
        }

        # Must not raise during load (parse) or validation.
        syc.loadData(config)
        syc.validate_data_tree()

        # The empty-string sentinel must not survive into the data tree: the
        # empty leaf-list becomes [] while the populated one is preserved.
        entry = None
        for top in syc.xlateJson.values():
            for cont in top.values():
                for lst in cont.values():
                    if isinstance(lst, list):
                        for e in lst:
                            if isinstance(e, dict) and e.get("deployment") == "DEPLOYMENT_ID":
                                entry = e
        assert entry is not None, "BGP_ALLOWED_PREFIXES entry not found in xlated data"
        assert entry.get("prefixes_v4", []) == []
        assert entry["prefixes_v6"] == ["fc00:f0::/64"]

        return

    def test_loaddata_quiet_suppresses_syslog_on_success(self, sonic_yang_data, monkeypatch):
        # With quiet=True, the informational "Try to load Data" sysLog
        # call must not be emitted. Exception path is covered below.
        # monkeypatch.setattr cleanly reverts the instance-level override
        # on teardown so state does not leak across tests.
        test_file = sonic_yang_data['test_file']
        syc = sonic_yang_data['syc']
        jIn = json.loads(self.readIjsonInput(test_file, 'SAMPLE_CONFIG_DB_JSON'))

        calls = []
        monkeypatch.setattr(syc, 'sysLog',
                            lambda *a, **kw: calls.append((a, kw)))

        syc.loadData(jIn, quiet=True)

        msgs = [kw.get('msg', '') for (_a, kw) in calls] + [
            a[0] for (a, _kw) in calls if a
        ]
        assert not any('Try to load Data' in str(m) for m in msgs), \
            "quiet=True must suppress 'Try to load Data' sysLog: {}".format(msgs)
        assert not any('Data Loading Failed' in str(m) for m in msgs), \
            "quiet=True must suppress 'Data Loading Failed' sysLog: {}".format(msgs)

        return

    def test_loaddata_quiet_suppresses_syslog_on_failure(self, sonic_yang_data, monkeypatch):
        # With quiet=True, the LOG_ERR "Data Loading Failed" sysLog call
        # must not be emitted even when parse_data_mem raises. The
        # SonicYangException must still be raised so the caller sees the
        # failure. monkeypatch.setattr cleanly reverts on teardown.
        test_file = sonic_yang_data['test_file']
        syc = sonic_yang_data['syc']
        jIn = json.loads(self.readIjsonInput(test_file, 'SAMPLE_CONFIG_DB_JSON'))

        calls = []

        def _boom(*a, **kw):
            raise RuntimeError('forced parse failure')

        monkeypatch.setattr(syc, 'sysLog',
                            lambda *a, **kw: calls.append((a, kw)))
        monkeypatch.setattr(syc.ctx, 'parse_data_mem', _boom)

        raised = False
        try:
            syc.loadData(jIn, quiet=True)
        except sy.SonicYangException:
            raised = True
        assert raised, "SonicYangException must still be raised even when quiet=True"

        msgs = [kw.get('msg', '') for (_a, kw) in calls] + [
            a[0] for (a, _kw) in calls if a
        ]
        assert not any('Data Loading Failed' in str(m) for m in msgs), \
            "quiet=True must suppress 'Data Loading Failed' sysLog on failure: {}".format(msgs)

        return

    def test_loaddata_default_logs_syslog_on_success(self, sonic_yang_data, monkeypatch):
        # Default (quiet=False) preserves existing behavior: the
        # "Try to load Data" sysLog call must be emitted on success.
        # monkeypatch.setattr cleanly reverts on teardown.
        test_file = sonic_yang_data['test_file']
        syc = sonic_yang_data['syc']
        jIn = json.loads(self.readIjsonInput(test_file, 'SAMPLE_CONFIG_DB_JSON'))

        calls = []
        monkeypatch.setattr(syc, 'sysLog',
                            lambda *a, **kw: calls.append((a, kw)))

        syc.loadData(jIn)

        msgs = [kw.get('msg', '') for (_a, kw) in calls] + [
            a[0] for (a, _kw) in calls if a
        ]
        assert any('Try to load Data' in str(m) for m in msgs), \
            "default quiet=False must log 'Try to load Data': {}".format(msgs)

        return

    BGP_NEIGHBOR_XPATH = "/sonic-bgp-neighbor:sonic-bgp-neighbor/BGP_NEIGHBOR/BGP_NEIGHBOR_LIST"

    def _leaf_type(self, syc, leaf):
        snodes = list(syc.ctx.find_path("{}/{}".format(self.BGP_NEIGHBOR_XPATH, leaf)))
        assert len(snodes) == 1
        return snodes[0].type()

    def test_union_member_types_keeps_trailing_leafrefs(self, sonic_yang_data):
        # neighbor is a union of inet:ip-address (itself a union of ipv4 and
        # ipv6) and four leafrefs; libyang compiles it flat into six members.
        syc = sonic_yang_data['syc']
        neighbor = self._leaf_type(syc, "neighbor")

        members = sy.SonicYang.union_member_types(neighbor)
        assert [m.basename() for m in members] == ['string', 'string'] + ['leafref'] * 4
        assert 'VLAN_SUB_INTERFACE_LIST' in members[-1].leafref_path()
        # union_types() pairs the six compiled members with the five parsed
        # ones and drops the last.
        assert len(list(neighbor.union_types())) == 5

    def test_union_member_types_of_non_union(self, sonic_yang_data):
        syc = sonic_yang_data['syc']
        assert sy.SonicYang.union_member_types(self._leaf_type(syc, "peer_group_name")) == []

    def test_yjson_union_keeps_trailing_leafrefs(self, sonic_yang_data):
        syc = sonic_yang_data['syc']

        def child(node, kind, name):
            children = node[kind] if isinstance(node[kind], list) else [node[kind]]
            return next(c for c in children if c['@name'] == name)

        module = next(m['module'] for m in syc.yJson if m['module']['@name'] == 'sonic-bgp-neighbor')
        node = child(module, 'container', 'sonic-bgp-neighbor')
        node = child(node, 'container', 'BGP_NEIGHBOR')
        node = child(node, 'list', 'BGP_NEIGHBOR_LIST')
        node = child(node, 'leaf', 'neighbor')
        members = node['type']['type']
        assert len(members) == 6
        assert 'VLAN_SUB_INTERFACE_LIST' in members[-1]['path']['@value']

    def teardown_class(self):
        pass