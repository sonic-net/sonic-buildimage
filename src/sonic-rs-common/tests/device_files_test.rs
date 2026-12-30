use std::fs;
use std::path::{Path, PathBuf};

use sonic_rs_common::device_info::BmcOs;
use sonic_rs_common::multi_asic::asic_presence_list_with;
use sonic_rs_common::DeviceInfo;

const PLATFORM: &str = "x86_64-mlnx_msn2700-r0";

fn device_root(machine_conf: &str) -> (tempfile::TempDir, PathBuf) {
    let dir = tempfile::tempdir().unwrap();
    fs::create_dir_all(dir.path().join("host")).unwrap();
    fs::write(dir.path().join("host/machine.conf"), machine_conf).unwrap();
    let platform_dir = dir.path().join("usr/share/sonic/device").join(PLATFORM);
    fs::create_dir_all(&platform_dir).unwrap();
    (dir, platform_dir)
}

fn write(path: &Path, content: &str) {
    fs::write(path, content).unwrap();
}

#[test]
fn platform_from_machine_conf() {
    let (dir, platform_dir) =
        device_root(&format!("onie_version=2019\nonie_platform={PLATFORM}\n"));
    let info = DeviceInfo::with_root(dir.path());
    assert_eq!(info.platform().as_deref(), Some(PLATFORM));
    assert_eq!(info.platform_dir(), Some(platform_dir));
    assert_eq!(info.machine_info().unwrap()["onie_version"], "2019");

    let (dir, _) = device_root("aboot_platform=x86_64-arista_7050_qx32\n");
    assert_eq!(
        DeviceInfo::with_root(dir.path()).platform().as_deref(),
        Some("x86_64-arista_7050_qx32")
    );

    let dir = tempfile::tempdir().unwrap();
    assert_eq!(DeviceInfo::with_root(dir.path()).platform(), None);
}

#[test]
fn single_asic_without_conf() {
    let (dir, _) = device_root(&format!("onie_platform={PLATFORM}\n"));
    let info = DeviceInfo::with_root(dir.path());
    assert_eq!(info.num_asics(), 1);
    assert!(!info.is_multi_asic());
    assert!(!info.is_supervisor());
    assert!(!info.is_disaggregated_chassis());
    assert!(!info.is_macsec_supported());
    assert!(info.is_chassis_config_absent());
    assert_eq!(
        asic_presence_list_with(&info, || panic!("no DB on a single ASIC")),
        vec![0]
    );
}

#[test]
fn multi_asic_line_card() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    write(
        &platform_dir.join("asic.conf"),
        "NUM_ASIC=4\nDEV_ID_ASIC_0=03:00.0\n",
    );
    let info = DeviceInfo::with_root(dir.path());
    assert_eq!(info.num_asics(), 4);
    assert!(info.is_multi_asic());
    assert_eq!(
        asic_presence_list_with(&info, || panic!("line cards do not read the DB")),
        vec![0, 1, 2, 3]
    );
}

#[test]
fn multi_asic_supervisor() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    write(&platform_dir.join("asic.conf"), "num_asic=12\n");
    write(
        &platform_dir.join("platform_env.conf"),
        "SUPERVISOR=1\ndisaggregated_chassis=0\nmacsec_enabled=1\n",
    );
    let info = DeviceInfo::with_root(dir.path());
    assert!(info.is_supervisor());
    assert!(info.is_macsec_supported());
    assert!(!info.is_disaggregated_chassis());
    let fabric = || {
        vec![
            "asic0".to_string(),
            "asic5".to_string(),
            "bogus".to_string(),
        ]
    };
    assert_eq!(asic_presence_list_with(&info, fabric), vec![0, 5]);

    write(
        &platform_dir.join("platform_expected_asic_list.conf"),
        "[0, 1, 4]\n",
    );
    assert_eq!(
        asic_presence_list_with(&info, || panic!("expected list wins")),
        vec![0, 1, 4]
    );
    write(
        &platform_dir.join("platform_expected_asic_list.conf"),
        "- 2\n- 3 # comment\n",
    );
    assert_eq!(info.expected_asic_list(), vec![2, 3]);
    write(
        &platform_dir.join("platform_expected_asic_list.conf"),
        "['0', 4]\n",
    );
    assert_eq!(info.expected_asic_list(), vec![0, 4]);
}

#[test]
fn any_supervisor_line_set_to_one_counts() {
    // As Python's is_supervisor: every line is read, not only the first with the key.
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    write(
        &platform_dir.join("platform_env.conf"),
        "supervisor=0\nSUPERVISOR=1\n",
    );
    assert!(DeviceInfo::with_root(dir.path()).is_supervisor());
    write(
        &platform_dir.join("platform_env.conf"),
        "supervisor=0\nsupervisor =1\n",
    );
    assert!(!DeviceInfo::with_root(dir.path()).is_supervisor());
}

#[test]
fn the_last_num_asic_counts() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    write(
        &platform_dir.join("asic.conf"),
        "NUM_ASIC=2\nDEV_ID_ASIC_0=03:00.0\nnum_asic=4\n",
    );
    assert_eq!(DeviceInfo::with_root(dir.path()).num_asics(), 4);
}

#[test]
fn disaggregated_chassis_key_is_case_sensitive() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    write(
        &platform_dir.join("platform_env.conf"),
        "DISAGGREGATED_CHASSIS=1\n",
    );
    assert!(!DeviceInfo::with_root(dir.path()).is_disaggregated_chassis());
    write(
        &platform_dir.join("platform_env.conf"),
        "disaggregated_chassis=1\n",
    );
    assert!(DeviceInfo::with_root(dir.path()).is_disaggregated_chassis());
}

#[test]
fn container_platform_dir_wins() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    write(&platform_dir.join("asic.conf"), "NUM_ASIC=2\n");
    let container = dir.path().join("usr/share/sonic/platform");
    fs::create_dir_all(&container).unwrap();
    write(&container.join("asic.conf"), "NUM_ASIC=6\n");
    let info = DeviceInfo::with_root(dir.path());
    assert_eq!(info.num_asics(), 6);
    assert_eq!(info.platform_dir(), Some(container));
}

#[test]
fn asic_type_from_sonic_version() {
    let (dir, _) = device_root(&format!("onie_platform={PLATFORM}\n"));
    fs::create_dir_all(dir.path().join("etc/sonic")).unwrap();
    write(
        &dir.path().join("etc/sonic/sonic_version.yml"),
        "build_version: 'master.1'\nasic_type: mellanox\ncommit_id: 'abc'\n",
    );
    assert_eq!(
        DeviceInfo::with_root(dir.path()).asic_type().as_deref(),
        Some("mellanox")
    );
}

#[test]
fn port_config_file() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    let info = DeviceInfo::with_root(dir.path());
    let hwsku = platform_dir.join("SKU");
    fs::create_dir_all(hwsku.join("0")).unwrap();
    assert_eq!(info.port_config_file("SKU", None), None);

    write(&hwsku.join("port_config.ini"), "# name lanes\n");
    assert_eq!(
        info.port_config_file("SKU", None),
        Some(hwsku.join("port_config.ini"))
    );
    assert_eq!(info.port_config_file("SKU", Some("0")), None);
    write(&hwsku.join("0/port_config.ini"), "");
    assert_eq!(
        info.port_config_file("SKU", Some("0")),
        Some(hwsku.join("0/port_config.ini"))
    );

    write(&hwsku.join("hwsku.json"), "{}");
    write(&platform_dir.join("platform.json"), r#"{"interfaces": {}}"#);
    assert_eq!(
        info.port_config_file("SKU", None),
        Some(hwsku.join("port_config.ini"))
    );
    write(
        &platform_dir.join("platform.json"),
        r#"{"interfaces": {"Ethernet0": {}}}"#,
    );
    assert_eq!(
        info.port_config_file("SKU", None),
        Some(platform_dir.join("platform.json"))
    );
}

#[test]
fn port_config_file_with_the_hwsku_json_of_an_asic() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    let info = DeviceInfo::with_root(dir.path());
    let hwsku = platform_dir.join("SKU");
    fs::create_dir_all(hwsku.join("0")).unwrap();
    write(
        &platform_dir.join("platform.json"),
        r#"{"interfaces": {"Ethernet0": {}}}"#,
    );
    assert_eq!(info.port_config_file("SKU", Some("0")), None);

    // Only the ASIC has a hwsku.json, and the ASIC has no port_config.ini.
    write(&hwsku.join("0/hwsku.json"), "{}");
    assert_eq!(
        info.port_config_file("SKU", Some("0")),
        Some(platform_dir.join("platform.json"))
    );
    assert_eq!(info.port_config_file("SKU", None), None);
}

#[test]
fn switch_host_and_switch_bmc_keys() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    let info = DeviceInfo::with_root(dir.path());
    assert!(!info.is_switch_host());
    assert!(!info.is_switch_bmc());

    write(
        &platform_dir.join("platform_env.conf"),
        " Switch_Host = 1 \n",
    );
    assert!(info.is_switch_host());
    assert!(!info.is_switch_bmc());
    // As Python's is_platform_env_key_present: the first line with the key decides.
    write(
        &platform_dir.join("platform_env.conf"),
        "switch_host=0\nswitch_host=1\nswitch_bmc=1\n",
    );
    assert!(!info.is_switch_host());
    assert!(info.is_switch_bmc());
    write(&platform_dir.join("platform_env.conf"), "switch_host=yes\n");
    assert!(!info.is_switch_host());
}

#[test]
fn bmc_address_from_bmc_json() {
    let (dir, _) = device_root(&format!("onie_platform={PLATFORM}\n"));
    let info = DeviceInfo::with_root(dir.path());
    assert_eq!(info.bmc_data(), None);
    assert_eq!(info.bmc_address(), None);

    fs::create_dir_all(dir.path().join("etc/sonic")).unwrap();
    let bmc_json = dir.path().join("etc/sonic/bmc.json");
    write(&bmc_json, "{not json");
    assert_eq!(info.bmc_data(), None);
    write(&bmc_json, r#"{"bmc_if_name": "bmc0"}"#);
    assert_eq!(info.bmc_data().unwrap()["bmc_if_name"], "bmc0");
    assert_eq!(info.bmc_address(), None);
    write(
        &bmc_json,
        r#"{"bmc_if_name": "bmc0", "bmc_if_addr": "169.254.100.2", "bmc_addr": "169.254.100.1"}"#,
    );
    assert_eq!(info.bmc_address().as_deref(), Some("169.254.100.1"));
    write(&bmc_json, r#"["169.254.100.1"]"#);
    assert_eq!(info.bmc_address(), None);
}

#[test]
fn bmc_os_from_the_hwsku_dir() {
    let (dir, platform_dir) = device_root(&format!("onie_platform={PLATFORM}\n"));
    let info = DeviceInfo::with_root(dir.path());
    // As Python's get_bmc_os: without the file, or with a value that it does not know, the BMC runs SONiC.
    assert_eq!(info.bmc_os(Some("SKU")), BmcOs::Sonic);
    assert_eq!(info.bmc_os(None), BmcOs::Sonic);

    let hwsku_dir = platform_dir.join("SKU");
    fs::create_dir_all(&hwsku_dir).unwrap();
    let bmc_os = hwsku_dir.join("bmc_os.json");
    write(&bmc_os, r#"{"os": "openbmc"}"#);
    assert_eq!(info.bmc_os(Some("SKU")), BmcOs::OpenBmc);
    assert_eq!(info.bmc_os(Some("OTHER")), BmcOs::Sonic);
    assert_eq!(info.bmc_os(None), BmcOs::Sonic);
    write(&bmc_os, r#"{"os": "sonic"}"#);
    assert_eq!(info.bmc_os(Some("SKU")), BmcOs::Sonic);
    for other in [
        r#"{"os": "OpenBMC"}"#,
        r#"{"os": 1}"#,
        r#"["openbmc"]"#,
        "{not json",
    ] {
        write(&bmc_os, other);
        assert_eq!(info.bmc_os(Some("SKU")), BmcOs::Sonic, "{other}");
    }

    // The container's platform directory wins, as for every platform file.
    let container_dir = dir.path().join("usr/share/sonic/platform/SKU");
    fs::create_dir_all(&container_dir).unwrap();
    write(&bmc_os, r#"{"os": "openbmc"}"#);
    assert_eq!(info.bmc_os(Some("SKU")), BmcOs::Sonic);
    write(&container_dir.join("bmc_os.json"), r#"{"os": "openbmc"}"#);
    assert_eq!(info.bmc_os(Some("SKU")), BmcOs::OpenBmc);
}
