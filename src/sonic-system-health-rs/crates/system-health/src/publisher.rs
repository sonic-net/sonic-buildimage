//! STATE_DB SYSTEM_HEALTH_INFO, written anew every cycle.

use anyhow::Result;
use chrono::{DateTime, Utc};
use indexmap::IndexMap;

use crate::bmc;
use crate::config::Config;
use crate::db::StateDb;
use crate::manager::CheckResult;

pub const SYSTEM_HEALTH_TABLE_NAME: &str = "SYSTEM_HEALTH_INFO";

/// As Python since sonic-net/sonic-buildimage#30410: every object with its message, which is empty when the object is
/// OK (but the BMC's two OK update entries keep their messages), an object of the BMC as "BMC:<name>"; then
/// `summary`, `last_updated` (UTC) and `polling_interval`.
pub fn health_fields(result: &CheckResult, polling_interval: &str, now: DateTime<Utc>) -> IndexMap<String, String> {
    let mut fields = IndexMap::new();
    for (category, objects) in &result.stats {
        for (name, object) in objects {
            let field = if category == bmc::CATEGORY {
                format!("BMC:{name}")
            } else {
                name.clone()
            };
            fields.insert(field, object.message.clone());
        }
    }
    fields.insert("summary".to_string(), result.summary.clone());
    fields.insert("last_updated".to_string(), now.format("%Y-%m-%dT%H:%M:%SZ").to_string());
    fields.insert("polling_interval".to_string(), polling_interval.to_string());
    fields
}

/// Writes every field in one HSET, then removes each field that the cycle did not write, one HDEL for each field.
/// Python replaces the table in one MULTI/EXEC transaction, which the swss-common C API does not have. Here a reader
/// never finds the table empty or with only some new fields, but between the HSET and the last HDEL it finds the new
/// fields together with the fields of objects that the cycle no longer has: a fault that has cleared reads as Not OK
/// for that moment, to the switch host's BMC check too. A table that cannot be read as a hash is deleted first, as
/// Python deletes it in any case.
pub fn publish(db: &dyn StateDb, result: &CheckResult, config: &Config) -> Result<()> {
    let fields = health_fields(result, &config.polling_interval_text(), Utc::now());
    let old = match db.get_all(SYSTEM_HEALTH_TABLE_NAME) {
        Ok(old) => old,
        Err(_) => {
            db.del(SYSTEM_HEALTH_TABLE_NAME)?;
            Default::default()
        }
    };
    let values: Vec<(String, String)> = fields.iter().map(|(f, v)| (f.clone(), v.clone())).collect();
    db.hmset(SYSTEM_HEALTH_TABLE_NAME, &values)?;
    let mut gone: Vec<String> = old.into_keys().filter(|f| !fields.contains_key(f)).collect();
    if gone.is_empty() {
        return Ok(());
    }
    gone.sort();
    db.hdel(SYSTEM_HEALTH_TABLE_NAME, &gone)
}

pub fn clear(db: &dyn StateDb) -> Result<()> {
    db.del(SYSTEM_HEALTH_TABLE_NAME)
}
