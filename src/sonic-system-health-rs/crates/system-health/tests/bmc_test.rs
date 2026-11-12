mod common;

use std::time::Duration;

use common::Harness;
use system_health::bmc::{link_status, BmcChecker, BmcDbError, CATEGORY};
use system_health::status::{CheckerInfo, ObjectInfo, STATUS_NOT_OK, STATUS_OK};

const BMC_JSON: &str = r#"{"bmc_if_name": "bmc0", "bmc_if_addr": "169.254.100.2",
    "bmc_addr": "169.254.100.1", "bmc_net_mask": "255.255.255.252"}"#;
const PING_BMC: &str = "ping -c 1 -W 3 -I bmc0 169.254.100.1";

fn switch_host(h: &Harness) {
    h.set_platform_file("platform_env.conf", "switch_host=1\n");
    h.set_bmc_json(BMC_JSON);
}

/// A switch host whose HwSKU says that its BMC runs OpenBMC, as ACS-SN6810_LD.
fn openbmc_switch_host(h: &Harness) {
    switch_host(h);
    h.config_db.set("DEVICE_METADATA", "localhost", &[("hwsku", "SKU")]);
    let hwsku_dir = h.platform_dir().join("SKU");
    std::fs::create_dir_all(&hwsku_dir).unwrap();
    std::fs::write(hwsku_dir.join("bmc_os.json"), r#"{"os": "openbmc"}"#).unwrap();
}

fn link_up(h: &Harness) {
    h.set_operstate("bmc0", "up\n");
    h.commands.set_success(PING_BMC);
}

fn link(up: bool, message: &str) -> (bool, String) {
    (up, message.to_string())
}

fn object(status: &str, message: &str) -> ObjectInfo {
    ObjectInfo {
        object_type: CATEGORY.to_string(),
        message: message.to_string(),
        status: status.to_string(),
    }
}

async fn check(h: &Harness) -> CheckerInfo {
    BmcChecker::new(&h.device).check(&h.ctx()).await
}

#[tokio::test]
async fn the_link_needs_a_bmc_platform() {
    let h = Harness::new();
    h.set_bmc_json(BMC_JSON);
    assert_eq!(
        link_status(&h.device, &h.commands).await,
        link(false, "Platform does not support BMC")
    );
}

#[tokio::test]
async fn the_link_needs_the_interface_and_the_peer_in_bmc_json() {
    let h = Harness::new();
    h.set_platform_file("platform_env.conf", "switch_host=1\n");
    let not_configured = link(false, "BMC interface not configured in bmc.json");
    assert_eq!(link_status(&h.device, &h.commands).await, not_configured);
    h.set_bmc_json(r#"{"bmc_if_name": "bmc0", "bmc_if_addr": "169.254.100.2"}"#);
    assert_eq!(link_status(&h.device, &h.commands).await, not_configured);
    h.set_bmc_json(r#"{"bmc_if_name": "", "bmc_addr": "169.254.100.1"}"#);
    assert_eq!(link_status(&h.device, &h.commands).await, not_configured);
}

#[tokio::test]
async fn a_link_that_cannot_pass_traffic_is_down() {
    let h = Harness::new();
    switch_host(&h);
    assert_eq!(
        link_status(&h.device, &h.commands).await,
        link(false, "bmc0 interface not found")
    );
    for state in ["down", "lowerlayerdown", "notpresent", "dormant", "testing"] {
        h.set_operstate("bmc0", &format!("{state}\n"));
        assert_eq!(
            link_status(&h.device, &h.commands).await,
            link(false, "bmc0 link is down"),
            "operstate {state}"
        );
    }
    assert!(h.commands.calls.borrow().is_empty(), "pinged a link that is down");
}

#[tokio::test]
async fn a_link_in_the_unknown_state_pings_the_bmc() {
    // A driver that does not report the link state leaves the operstate "unknown" with the carrier on, as the USB
    // link to the BMC of SN6600_LD and SN6810_LD. The kernel says to take such an interface as usable, so the ping
    // decides.
    let h = Harness::new();
    switch_host(&h);
    h.set_operstate("bmc0", "unknown\n");
    assert_eq!(
        link_status(&h.device, &h.commands).await,
        link(false, "bmc0 peer 169.254.100.1 unreachable")
    );
    assert_eq!(
        *h.commands.calls.borrow(),
        [(PING_BMC.to_string(), Duration::from_secs(10))]
    );
    h.commands.set_success(PING_BMC);
    assert_eq!(link_status(&h.device, &h.commands).await, link(true, ""));
}

#[tokio::test]
async fn an_up_link_pings_the_bmc() {
    let h = Harness::new();
    switch_host(&h);
    h.set_operstate("bmc0", "up\n");
    assert_eq!(
        link_status(&h.device, &h.commands).await,
        link(false, "bmc0 peer 169.254.100.1 unreachable")
    );
    assert_eq!(
        *h.commands.calls.borrow(),
        [(PING_BMC.to_string(), Duration::from_secs(10))]
    );
    h.commands.set_success(PING_BMC);
    assert_eq!(link_status(&h.device, &h.commands).await, link(true, ""));
}

#[tokio::test]
async fn the_bmc_pings_the_address_of_its_own_interface() {
    let h = Harness::new();
    h.set_platform_file("platform_env.conf", "switch_bmc=1\n");
    h.set_bmc_json(BMC_JSON);
    h.set_operstate("bmc0", "up\n");
    h.commands.set_success("ping -c 1 -W 3 -I bmc0 169.254.100.2");
    assert_eq!(link_status(&h.device, &h.commands).await, link(true, ""));
}

#[tokio::test]
async fn a_bmc_without_an_address_is_not_ok() {
    let h = Harness::new();
    h.set_platform_file("platform_env.conf", "switch_host=1\n");
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC"),
        Some(&object(STATUS_NOT_OK, "BMC address not configured"))
    );
    assert!(info.has_not_ok());
    assert!(h.bmc_db.reads.borrow().is_empty());
}

#[tokio::test]
async fn a_link_that_is_down_is_a_connectivity_fault() {
    let h = Harness::new();
    switch_host(&h);
    h.set_operstate("bmc0", "down\n");
    let info = check(&h).await;
    assert_eq!(info.info().len(), 1);
    assert_eq!(
        info.get("BMC-Connectivity"),
        Some(&object(STATUS_NOT_OK, "bmc0 link is down"))
    );
    h.set_operstate("bmc0", "up\n");
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC-Connectivity"),
        Some(&object(STATUS_NOT_OK, "bmc0 peer 169.254.100.1 unreachable"))
    );
    assert!(h.bmc_db.reads.borrow().is_empty());
}

#[tokio::test]
async fn the_bmc_behind_a_link_in_the_unknown_state_is_read() {
    let h = Harness::new();
    switch_host(&h);
    h.set_operstate("bmc0", "unknown\n");
    h.commands.set_success(PING_BMC);
    h.bmc_db.set(&[("summary", "OK"), ("database", "")]);
    let info = check(&h).await;
    assert_eq!(info.get("BMC-Connectivity"), None);
    assert_eq!(info.get("database"), Some(&object(STATUS_OK, "")));
    assert!(!info.has_not_ok());
    assert_eq!(*h.bmc_db.reads.borrow(), ["169.254.100.1"]);
}

#[tokio::test]
async fn a_failed_connection_or_read_is_a_connectivity_fault() {
    let h = Harness::new();
    switch_host(&h);
    link_up(&h);
    h.bmc_db
        .set_error(BmcDbError::Connect("Connection refused".to_string()));
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC-Connectivity"),
        Some(&object(
            STATUS_NOT_OK,
            "Cannot connect to BMC Redis: Connection refused"
        ))
    );
    h.bmc_db.set_error(BmcDbError::Read("Broken pipe".to_string()));
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC-Connectivity"),
        Some(&object(STATUS_NOT_OK, "Error reading BMC health data: Broken pipe"))
    );
    assert_eq!(*h.bmc_db.reads.borrow(), ["169.254.100.1", "169.254.100.1"]);
}

#[tokio::test]
async fn an_empty_table_is_no_data() {
    let h = Harness::new();
    switch_host(&h);
    link_up(&h);
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC"),
        Some(&object(STATUS_NOT_OK, "No BMC health data available"))
    );
}

#[tokio::test]
async fn every_object_of_the_bmc_is_reported() {
    let h = Harness::new();
    switch_host(&h);
    link_up(&h);
    h.bmc_db.set(&[
        ("summary", "Not OK"),
        ("last_updated", "2026-09-29T10:00:00Z"),
        ("polling_interval", "300"),
        ("pmon", "pmon is not running"),
        ("database", ""),
    ]);
    let info = check(&h).await;
    // The update entries first, then the objects in the order of their names, as Python's hgetall gives them.
    assert_eq!(
        info.info().keys().collect::<Vec<_>>(),
        ["BMC-LastUpdate", "BMC-RefreshInterval", "database", "pmon"]
    );
    assert_eq!(
        info.get("BMC-LastUpdate"),
        Some(&object(STATUS_OK, "Last updated: 2026-09-29T10:00:00Z"))
    );
    assert_eq!(
        info.get("BMC-RefreshInterval"),
        Some(&object(STATUS_OK, "BMC Refresh Interval: 300s"))
    );
    assert_eq!(info.get("database"), Some(&object(STATUS_OK, "")));
    assert_eq!(info.get("pmon"), Some(&object(STATUS_NOT_OK, "pmon is not running")));
    assert!(info.has_not_ok());
}

#[tokio::test]
async fn a_healthy_bmc_without_update_fields_is_ok() {
    let h = Harness::new();
    switch_host(&h);
    link_up(&h);
    h.bmc_db.set(&[("summary", "OK"), ("database", "")]);
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC-LastUpdate"),
        Some(&object(STATUS_OK, "Last updated: unknown"))
    );
    assert_eq!(
        info.get("BMC-RefreshInterval"),
        Some(&object(STATUS_OK, "BMC Refresh Interval: unknown"))
    );
    assert!(!info.has_not_ok());
    // A refresh interval of "unknown" in the table gets no unit either, as in Python.
    h.bmc_db.set(&[("polling_interval", "unknown"), ("database", "")]);
    assert_eq!(
        check(&h).await.get("BMC-RefreshInterval"),
        Some(&object(STATUS_OK, "BMC Refresh Interval: unknown"))
    );
}

#[tokio::test]
async fn the_address_is_read_once() {
    // As Python's BmcChecker, which reads it in its constructor.
    let h = Harness::new();
    switch_host(&h);
    link_up(&h);
    h.bmc_db.set(&[("database", "")]);
    let checker = BmcChecker::new(&h.device);
    h.set_bmc_json(&BMC_JSON.replace("\"bmc_addr\": \"169.254.100.1\",", ""));
    let info = checker.check(&h.ctx()).await;
    // The link check reads bmc.json each time, as ChassisBase.get_bmc_if_link_status: without bmc_addr it fails.
    assert_eq!(
        info.get("BMC-Connectivity"),
        Some(&object(STATUS_NOT_OK, "BMC interface not configured in bmc.json"))
    );
    assert!(h.bmc_db.reads.borrow().is_empty());
}

#[tokio::test]
async fn an_openbmc_bmc_gets_only_the_link_check() {
    // An OpenBMC BMC has no SONiC Redis: the platform API reaches it over Redfish.
    let h = Harness::new();
    openbmc_switch_host(&h);
    link_up(&h);
    let info = check(&h).await;
    assert!(info.info().is_empty(), "{:?}", info.info());
    assert!(h.commands.was_run(PING_BMC));
    assert!(h.bmc_db.reads.borrow().is_empty(), "read the Redis of an OpenBMC BMC");
    h.set_operstate("bmc0", "down\n");
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC-Connectivity"),
        Some(&object(STATUS_NOT_OK, "bmc0 link is down"))
    );
}

#[tokio::test]
async fn the_bmc_os_comes_from_the_hwsku_in_config_db() {
    let h = Harness::new();
    openbmc_switch_host(&h);
    link_up(&h);
    // Another HwSKU has no bmc_os.json, so its BMC runs SONiC, Python's default, and its Redis is read.
    h.config_db.set("DEVICE_METADATA", "localhost", &[("hwsku", "OTHER")]);
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC"),
        Some(&object(STATUS_NOT_OK, "No BMC health data available"))
    );
    assert_eq!(*h.bmc_db.reads.borrow(), ["169.254.100.1"]);
}

#[tokio::test]
async fn without_a_hwsku_the_bmc_runs_sonic() {
    let h = Harness::new();
    switch_host(&h);
    link_up(&h);
    let info = check(&h).await;
    assert_eq!(
        info.get("BMC"),
        Some(&object(STATUS_NOT_OK, "No BMC health data available"))
    );
    assert_eq!(*h.bmc_db.reads.borrow(), ["169.254.100.1"]);
}
