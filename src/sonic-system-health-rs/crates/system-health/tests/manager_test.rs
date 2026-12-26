mod common;

use std::time::Duration;

use async_trait::async_trait;
use common::Harness;
use serde_json::{json, Value};
use system_health::config::{Config, CONFIG_FILE};
use system_health::db::memory::MemoryStateDb;
use system_health::db::{FieldMap, StateDb};
use system_health::led::{LedSet, NoLed, StatusLed};
use system_health::manager::{CheckResult, HealthCheckManager};
use system_health::publisher::{self, SYSTEM_HEALTH_TABLE_NAME};
use system_health::status::{CategoryInfo, ObjectInfo, Stats, STATUS_NOT_OK, STATUS_OK};
use system_health::user_defined::UserDefinedChecker;

#[derive(Default)]
struct RecordingLed {
    colors: Vec<String>,
}

#[async_trait(?Send)]
impl StatusLed for RecordingLed {
    async fn set_status(&mut self, color: &str) -> LedSet {
        self.colors.push(color.to_string());
        LedSet::Done(true)
    }

    async fn get_status(&mut self) -> String {
        self.colors.last().cloned().unwrap_or_default()
    }
}

fn healthy(h: &Harness) {
    h.add_container("swss", "program:orchagent\n", &[("orchagent", "RUNNING")]);
    h.state_db.set(
        "TEMPERATURE_INFO|ASIC",
        &[("temperature", "20"), ("high_threshold", "21")],
    );
}

fn manager(h: &Harness, config_json: &str) -> HealthCheckManager {
    let path = h.platform_dir().join(CONFIG_FILE);
    std::fs::write(&path, config_json).unwrap();
    let monitrc = h.dir.path().join("monitrc");
    std::fs::write(&monitrc, "set daemon 60\n    with start delay 300    # delay\n").unwrap();
    HealthCheckManager::new(Config::new(path, monitrc))
}

const CONFIG: &str = r#"{"devices_to_ignore": ["psu", "fan"], "polling_interval": 30,
    "led_color": {"fault": "amber", "normal": "green", "booting": "orange_blink"}}"#;

#[tokio::test]
async fn healthy_system_is_green() {
    let h = Harness::new();
    healthy(&h);
    let mut led = RecordingLed::default();
    let result = manager(&h, CONFIG).check(&h.ctx(), &mut led).await;
    assert_eq!(result.summary, STATUS_OK);
    assert_eq!(led.colors, ["green"]);
    assert_eq!(result.stats.keys().collect::<Vec<_>>(), ["Services", "Hardware"]);
}

#[tokio::test]
async fn led_is_booting_during_monit_start_delay_then_fault() {
    let h = Harness::new();
    h.state_db.set(
        "TEMPERATURE_INFO|ASIC",
        &[("temperature", "30"), ("high_threshold", "21")],
    );
    let mut manager = manager(&h, CONFIG);
    let mut led = RecordingLed::default();

    h.set_uptime(120.0);
    let result = manager.check(&h.ctx(), &mut led).await;
    assert_eq!(result.summary, STATUS_NOT_OK);
    h.set_uptime(301.0);
    manager.check(&h.ctx(), &mut led).await;
    assert_eq!(led.colors, ["orange_blink", "amber"]);
}

#[tokio::test]
async fn default_led_colors_without_led_config() {
    let h = Harness::new();
    h.state_db.set(
        "TEMPERATURE_INFO|ASIC",
        &[("temperature", "30"), ("high_threshold", "21")],
    );
    let mut led = RecordingLed::default();
    h.set_uptime(5000.0);
    manager(&h, r#"{"devices_to_ignore": ["psu", "fan"]}"#)
        .check(&h.ctx(), &mut led)
        .await;
    assert_eq!(led.colors, ["red"]);
}

#[tokio::test]
async fn checker_error_is_reported_as_internal() {
    let h = Harness::new();
    healthy(&h);
    h.config_db.set("FEATURE", "bgp", &[("auto_restart", "enabled")]);
    let mut led = RecordingLed::default();
    let result = manager(&h, CONFIG).check(&h.ctx(), &mut led).await;
    assert_eq!(result.summary, STATUS_NOT_OK);
    let internal = &result.stats["Internal"]["ServiceChecker"];
    assert_eq!(internal.object_type, "Internal");
    assert_eq!(
        internal.message,
        "Failed to perform health check for ServiceChecker due to exception - KeyError('state')"
    );
    assert!(!result.stats.contains_key("Services"));
}

#[tokio::test]
async fn user_defined_checkers_merge_by_category() {
    let h = Harness::new();
    healthy(&h);
    h.commands
        .set("check_a", "MyCategory\nDevice1:OK\nDevice2:Out of power\n");
    h.commands
        .set("check_b", "  MyCategory  \n\n Device3 : OK \nno colon here\n");
    h.commands.set("check_c", "Hardware\nfan9:Broken\n");
    let config = r#"{"devices_to_ignore": ["psu", "fan"], "polling_interval": 45,
        "user_defined_checkers": ["check_a", "check_b", "check_c", "check_missing", "check_a"]}"#;
    let mut led = RecordingLed::default();
    let result = manager(&h, config).check(&h.ctx(), &mut led).await;

    let my = &result.stats["MyCategory"];
    assert_eq!(my.keys().collect::<Vec<_>>(), ["Device1", "Device2", "Device3"]);
    assert_eq!(my["Device2"].message, "Out of power");
    assert_eq!(my["Device2"].object_type, "UserDefine");
    assert_eq!(my["Device3"].status, STATUS_OK);
    assert_eq!(result.stats["Hardware"]["fan9"].message, "Broken");
    let failed = &result.stats["UserDefine"]["UserDefinedChecker - check_missing"];
    assert_eq!(failed.message, "Failed to get output of command \"check_missing\"");
    assert_eq!(
        result.stats.keys().collect::<Vec<_>>(),
        ["Services", "Hardware", "MyCategory", "UserDefine"]
    );
    let user_calls: Vec<_> = h
        .commands
        .calls
        .borrow()
        .iter()
        .filter(|(c, _)| c.starts_with("check_"))
        .cloned()
        .collect();
    assert_eq!(user_calls.len(), 4);
    // A 45 s interval: the commands still get 60 s.
    assert!(user_calls
        .iter()
        .all(|(_, timeout)| *timeout == Duration::from_secs(60)));
}

/// A user-defined command gets the polling interval, but at least 60 s: Pensando polls every 20 s.
#[tokio::test]
async fn user_defined_checks_get_the_interval_but_at_least_60_seconds() {
    for (interval, expected) in [
        ("20", Duration::from_secs(60)),
        ("90", Duration::from_secs(90)),
        ("1e300", Duration::MAX),
    ] {
        let h = Harness::new();
        healthy(&h);
        let config = format!(r#"{{"polling_interval": {interval}, "user_defined_checkers": ["check_a"]}}"#);
        manager(&h, &config).check(&h.ctx(), &mut RecordingLed::default()).await;
        let calls = h.commands.calls.borrow();
        let (_, timeout) = calls.iter().find(|(c, _)| c == "check_a").unwrap();
        assert_eq!(*timeout, expected, "polling_interval {interval}");
    }
}

/// A cycle that lost its Redis connection sets no LED: healthd exits, and its next run sets it.
#[tokio::test]
async fn a_cycle_after_a_redis_connection_error_sets_no_led() {
    let h = Harness::new();
    healthy(&h);
    let broken: Result<(), std::io::Error> = Err(std::io::Error::other("Broken pipe"));
    assert!(h.redis.check(broken, || false).is_err());
    let mut led = RecordingLed::default();
    manager(&h, CONFIG).check(&h.ctx(), &mut led).await;
    assert!(led.colors.is_empty());
}

/// The vendor's platform failed to load: the checks run, the LED is not set and reads as not available.
#[tokio::test]
async fn without_the_platform_api_the_checks_run_without_the_led() {
    let h = Harness::new();
    healthy(&h);
    let mut led = NoLed;
    let result = manager(&h, CONFIG).check(&h.ctx(), &mut led).await;
    assert_eq!(result.summary, STATUS_OK);
    assert_eq!(led.set_status("green").await, LedSet::Skipped);
    assert_eq!(led.get_status().await, "N/A");
}

/// The vendors' check scripts (BlueField, Pensando, Super Micro), with outputs in their formats, give the categories,
/// objects and summary the Python health_checker gave (vendor_checks.json). Commands run in file order; Python ran
/// them in the order of a set.
#[tokio::test]
async fn vendor_check_scripts_as_in_python() {
    let golden: Value = serde_json::from_str(include_str!("vendor_checks.json")).unwrap();
    for case in golden.as_array().unwrap() {
        let h = Harness::new();
        healthy(&h);
        let mut commands = Vec::new();
        for output in case["outputs"].as_array().unwrap() {
            let command = output[0].as_str().unwrap();
            h.commands.set(command, output[1].as_str().unwrap());
            commands.push(command);
        }
        let config = json!({"devices_to_ignore": ["psu", "fan"], "user_defined_checkers": commands}).to_string();
        let result = manager(&h, &config).check(&h.ctx(), &mut RecordingLed::default()).await;
        let stats: Vec<Value> = result
            .stats
            .iter()
            .filter(|(category, _)| !["Services", "Hardware"].contains(&category.as_str()))
            .map(|(category, info)| {
                let objects: Vec<Value> = info
                    .iter()
                    .map(|(name, o)| json!([name, {"type": o.object_type, "status": o.status, "message": o.message}]))
                    .collect();
                json!([category, objects])
            })
            .collect();
        assert_eq!(Value::from(stats), case["python"]["stats"], "{}", case["case"]);
        assert_eq!(result.summary, case["python"]["summary"], "{}", case["case"]);
    }
}

#[tokio::test]
async fn user_defined_checker_alone() {
    let h = Harness::new();
    h.commands.set("echo", "   \n  \n");
    let (category, info) = UserDefinedChecker::new("echo")
        .check(&h.commands, Duration::from_secs(1))
        .await;
    assert_eq!(category, "UserDefine");
    assert_eq!(
        info.get("UserDefinedChecker - echo").unwrap().message,
        "Failed to get output of command \"echo\""
    );
}

#[tokio::test]
async fn publish_writes_every_object_and_removes_the_rest() {
    let h = Harness::new();
    h.state_db.set(
        "TEMPERATURE_INFO|ASIC",
        &[("temperature", "30"), ("high_threshold", "21")],
    );
    // A field of an earlier writer: it is not an object of this cycle.
    h.state_db.set(SYSTEM_HEALTH_TABLE_NAME, &[("stale", "gone")]);
    let mut manager = manager(&h, CONFIG);
    let mut led = RecordingLed::default();
    let result = manager.check(&h.ctx(), &mut led).await;
    publisher::publish(&h.state_db, &result, &manager.config).unwrap();
    let table = h.state_db.entry(SYSTEM_HEALTH_TABLE_NAME).unwrap();
    assert_eq!(table["summary"], STATUS_NOT_OK);
    assert_eq!(
        table["ASIC"],
        "ASIC temperature is too hot, temperature=30.0, threshold=21.0"
    );
    assert_eq!(table["system"], "no critical process found");
    // OK objects too, with an empty message, as Python since sonic-net/sonic-buildimage#30410.
    assert_eq!(table["sonic"], "");
    assert_eq!(table["polling_interval"], "30");
    assert!(!table.contains_key("stale"));

    healthy(&h);
    let result = manager.check(&h.ctx(), &mut led).await;
    publisher::publish(&h.state_db, &result, &manager.config).unwrap();
    let table = h.state_db.entry(SYSTEM_HEALTH_TABLE_NAME).unwrap();
    assert_eq!(table["summary"], STATUS_OK);
    assert_eq!(table["ASIC"], "");
    assert_eq!(table["swss:orchagent"], "");
    // An object of the last cycle that this cycle did not check.
    assert!(!table.contains_key("system"));
    let objects = result.stats.values().map(CategoryInfo::len).sum::<usize>();
    assert_eq!(table.len(), objects + 3);

    publisher::clear(&h.state_db).unwrap();
    assert!(h.state_db.entry(SYSTEM_HEALTH_TABLE_NAME).is_none());
}

fn object(status: &str, message: &str) -> ObjectInfo {
    ObjectInfo {
        object_type: "Process".to_string(),
        message: message.to_string(),
        status: status.to_string(),
    }
}

#[test]
fn health_fields_name_the_bmc_objects_and_describe_the_table() {
    let mut stats = Stats::new();
    let services = stats.entry("Services".to_string()).or_default();
    services.insert("redis".to_string(), object(STATUS_OK, ""));
    services.insert("syncd".to_string(), object(STATUS_NOT_OK, "syncd is not running"));
    let bmc = stats.entry("BMC".to_string()).or_default();
    bmc.insert("pmon".to_string(), object(STATUS_NOT_OK, "pmon is not running"));
    bmc.insert("database".to_string(), object(STATUS_OK, ""));
    let result = CheckResult {
        stats,
        summary: STATUS_NOT_OK.to_string(),
        led_color: "red".to_string(),
    };
    let now = chrono::DateTime::parse_from_rfc3339("2026-12-15T03:04:05.678+02:00").unwrap();
    let fields = publisher::health_fields(&result, "60", now.into());
    assert_eq!(
        fields.into_iter().collect::<Vec<_>>(),
        [
            ("redis", ""),
            ("syncd", "syncd is not running"),
            ("BMC:pmon", "pmon is not running"),
            ("BMC:database", ""),
            ("summary", STATUS_NOT_OK),
            ("last_updated", "2026-12-15T01:04:05Z"),
            ("polling_interval", "60"),
        ]
        .map(|(f, v)| (f.to_string(), v.to_string()))
    );
}

/// STATE_DB whose SYSTEM_HEALTH_INFO cannot be read as a hash, as with a key of another type.
struct WrongType<'a>(&'a MemoryStateDb);

impl StateDb for WrongType<'_> {
    fn keys(&self, pattern: &str) -> anyhow::Result<Vec<String>> {
        self.0.keys(pattern)
    }

    fn get(&self, key: &str, field: &str) -> anyhow::Result<Option<String>> {
        self.0.get(key, field)
    }

    fn get_all(&self, key: &str) -> anyhow::Result<FieldMap> {
        if key == SYSTEM_HEALTH_TABLE_NAME && self.0.exists(key)? {
            anyhow::bail!("WRONGTYPE Operation against a key holding the wrong kind of value");
        }
        self.0.get_all(key)
    }

    fn hmset(&self, key: &str, values: &[(String, String)]) -> anyhow::Result<()> {
        self.0.hmset(key, values)
    }

    fn hdel(&self, key: &str, fields: &[String]) -> anyhow::Result<()> {
        self.0.hdel(key, fields)
    }

    fn exists(&self, key: &str) -> anyhow::Result<bool> {
        self.0.exists(key)
    }

    fn del(&self, key: &str) -> anyhow::Result<()> {
        self.0.del(key)
    }

    fn delete_all_by_pattern(&self, pattern: &str) -> anyhow::Result<()> {
        self.0.delete_all_by_pattern(pattern)
    }
}

#[tokio::test]
async fn a_table_that_cannot_be_read_is_written_anew() {
    // Python deleted the table first, so a key of another type did not stop it either.
    let h = Harness::new();
    healthy(&h);
    h.state_db.set(SYSTEM_HEALTH_TABLE_NAME, &[("stale", "gone")]);
    let mut manager = manager(&h, CONFIG);
    let result = manager.check(&h.ctx(), &mut RecordingLed::default()).await;
    publisher::publish(&WrongType(&h.state_db), &result, &manager.config).unwrap();
    let table = h.state_db.entry(SYSTEM_HEALTH_TABLE_NAME).unwrap();
    assert_eq!(table["summary"], STATUS_OK);
    assert!(!table.contains_key("stale"));
}

const BMC_JSON: &str = r#"{"bmc_if_name": "bmc0", "bmc_addr": "169.254.100.1"}"#;

#[tokio::test]
async fn a_switch_host_checks_its_bmc_after_the_hardware() {
    let h = Harness::new();
    healthy(&h);
    h.set_platform_file("platform_env.conf", "switch_host=1\n");
    h.set_bmc_json(BMC_JSON);
    h.set_operstate("bmc0", "up\n");
    h.commands.set_success("ping -c 1 -W 3 -I bmc0 169.254.100.1");
    h.bmc_db.set(&[("summary", "Not OK"), ("pmon", "pmon is not running")]);
    h.commands.set("check_a", "MyCategory\nDevice1:OK\n");
    let config = r#"{"devices_to_ignore": ["psu", "fan"], "user_defined_checkers": ["check_a"]}"#;
    let mut led = RecordingLed::default();
    let result = manager(&h, config).check(&h.ctx(), &mut led).await;
    assert_eq!(
        result.stats.keys().collect::<Vec<_>>(),
        ["Services", "Hardware", "BMC", "MyCategory"]
    );
    assert_eq!(result.stats["BMC"]["pmon"].message, "pmon is not running");
    assert_eq!(result.summary, STATUS_NOT_OK);
    assert_eq!(*h.bmc_db.reads.borrow(), ["169.254.100.1"]);

    h.bmc_db.set(&[("summary", "OK"), ("pmon", "")]);
    let result = manager(&h, config).check(&h.ctx(), &mut led).await;
    assert_eq!(result.summary, STATUS_OK);
}

#[tokio::test]
async fn other_systems_have_no_bmc_check() {
    let h = Harness::new();
    healthy(&h);
    h.set_bmc_json(BMC_JSON);
    let result = manager(&h, CONFIG).check(&h.ctx(), &mut RecordingLed::default()).await;
    assert_eq!(result.stats.keys().collect::<Vec<_>>(), ["Services", "Hardware"]);
    assert!(h.bmc_db.reads.borrow().is_empty());
}

#[tokio::test]
async fn critical_process_state_is_kept_across_cycles() {
    let h = Harness::new();
    healthy(&h);
    let mut manager = manager(&h, CONFIG);
    let mut led = RecordingLed::default();
    manager.check(&h.ctx(), &mut led).await;
    std::fs::remove_file(h.merged_dir("swss").join("etc/supervisor/critical_processes")).unwrap();
    h.set_supervisor("swss", &[("orchagent", "STOPPED")]);
    let result = manager.check(&h.ctx(), &mut led).await;
    assert_eq!(result.stats["Services"]["swss:orchagent"].status, STATUS_NOT_OK);
}
