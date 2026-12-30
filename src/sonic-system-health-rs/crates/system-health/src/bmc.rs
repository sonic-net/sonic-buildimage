//! The BMC of a switch host, as Python's BmcChecker (sonic-net/sonic-buildimage#30410): the link to the BMC, then
//! the SYSTEM_HEALTH_INFO table that the BMC's own healthd writes in the BMC's STATE_DB. A BMC that runs OpenBMC
//! gets only the link check.

use std::collections::BTreeMap;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::time::{Duration, Instant};

use async_trait::async_trait;
use serde_json::Value;
use sonic_rs_common::device_info::BmcOs;
use sonic_rs_common::DeviceInfo;

use crate::command::CommandRunner;
use crate::context::CheckContext;
use crate::publisher::SYSTEM_HEALTH_TABLE_NAME;
use crate::status::CheckerInfo;

pub const CATEGORY: &str = "BMC";
/// Fields of SYSTEM_HEALTH_INFO that describe the table, not an object.
pub const META_FIELDS: [&str; 3] = ["summary", "last_updated", "polling_interval"];
const STATE_DB_ID: &str = "6";
const REDIS_PORT: u16 = 6379;
/// Python's connect and read timeouts: the longest wait of one socket call.
const SOCKET_TIMEOUT: Duration = Duration::from_secs(5);
/// The two timeouts together: the longest wait of a whole read.
const READ_LIMIT: Duration = Duration::from_secs(10);
const PING_TIMEOUT: Duration = Duration::from_secs(10);
const NO_ANSWER: &str = "the BMC did not answer in time";
/// The address resolution is the one step without a socket timeout: the check waits this much longer than the limit,
/// so that a socket timeout always comes first.
const RESOLVE_MARGIN: Duration = Duration::from_millis(500);

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum BmcDbError {
    Connect(String),
    Read(String),
}

#[async_trait(?Send)]
pub trait BmcDb {
    /// The fields of SYSTEM_HEALTH_INFO in the STATE_DB of the BMC at `address`, in the order of their names, as
    /// Python's hgetall gives them.
    async fn system_health(&self, address: &str) -> Result<BTreeMap<String, String>, BmcDbError>;
}

pub struct BmcChecker {
    address: Option<String>,
}

impl BmcChecker {
    pub const NAME: &'static str = "BmcChecker";

    /// Reads the BMC address once, as Python's constructor.
    pub fn new(device: &DeviceInfo) -> Self {
        Self {
            address: device.bmc_address().filter(|a| !a.is_empty()),
        }
    }

    pub async fn check(&self, ctx: &CheckContext<'_>) -> CheckerInfo {
        let mut info = CheckerInfo::default();
        let Some(address) = &self.address else {
            info.set_object_not_ok(CATEGORY, "BMC", "BMC address not configured");
            return info;
        };
        let (up, message) = link_status(ctx.device, ctx.commands).await;
        if !up {
            info.set_object_not_ok(CATEGORY, "BMC-Connectivity", message);
            return info;
        }
        // An OpenBMC BMC has no SONiC Redis: the platform API (BMCBase) reaches it over Redfish. Python's BmcChecker
        // reads Redis in any case, and is always Not OK there.
        if bmc_os(ctx) == BmcOs::OpenBmc {
            return info;
        }
        let data = match ctx.bmc_db.system_health(address).await {
            Ok(data) => data,
            Err(BmcDbError::Connect(e)) => {
                info.set_object_not_ok(
                    CATEGORY,
                    "BMC-Connectivity",
                    format!("Cannot connect to BMC Redis: {e}"),
                );
                return info;
            }
            Err(BmcDbError::Read(e)) => {
                info.set_object_not_ok(
                    CATEGORY,
                    "BMC-Connectivity",
                    format!("Error reading BMC health data: {e}"),
                );
                return info;
            }
        };
        if data.is_empty() {
            info.set_object_not_ok(CATEGORY, "BMC", "No BMC health data available");
            return info;
        }

        let field = |name| data.get(name).map_or("unknown", String::as_str);
        let polling_interval = match field("polling_interval") {
            "unknown" => "unknown".to_string(),
            interval => format!("{interval}s"),
        };
        info.set_object_ok_with_message(
            CATEGORY,
            "BMC-LastUpdate",
            format!("Last updated: {}", field("last_updated")),
        );
        info.set_object_ok_with_message(
            CATEGORY,
            "BMC-RefreshInterval",
            format!("BMC Refresh Interval: {polling_interval}"),
        );
        for (name, value) in &data {
            if META_FIELDS.contains(&name.as_str()) {
                continue;
            }
            if value.is_empty() {
                info.set_object_ok(CATEGORY, name);
            } else {
                info.set_object_not_ok(CATEGORY, name, value.clone());
            }
        }
        info
    }
}

/// The operating system of the BMC, from the HwSKU in CONFIG_DB, as device_info.get_bmc_os. A failed read gives no
/// HwSKU, so SONiC, as Python's default after an exception.
fn bmc_os(ctx: &CheckContext<'_>) -> BmcOs {
    let hwsku = ctx
        .config_db
        .get_table("DEVICE_METADATA")
        .ok()
        .and_then(|table| table.get("localhost")?.get("hwsku").cloned())
        .filter(|hwsku| !hwsku.is_empty());
    ctx.device.bmc_os(hwsku.as_deref())
}

/// The link to the BMC, as the default ChassisBase.get_bmc_if_link_status of sonic-platform-common: the operstate
/// of the BMC interface in sysfs, then one ping of the peer. A copy, as the platform API that the Rust daemon calls
/// does not have this method; no vendor overrides it. One change: Python takes only "up", but "unknown" also goes
/// on to the ping. A driver that does not report the link state leaves that value, with the carrier on, as on the
/// USB link to the BMC of SN6600_LD and SN6810_LD, and the kernel says to take such an interface as usable.
pub async fn link_status(device: &DeviceInfo, commands: &dyn CommandRunner) -> (bool, String) {
    let switch_host = device.is_switch_host();
    if !switch_host && !device.is_switch_bmc() {
        return (false, "Platform does not support BMC".to_string());
    }
    let data = device.bmc_data().unwrap_or(Value::Null);
    let field = |name| data.get(name).and_then(Value::as_str).filter(|v| !v.is_empty());
    let peer = if switch_host { "bmc_addr" } else { "bmc_if_addr" };
    let (Some(iface), Some(peer)) = (field("bmc_if_name"), field(peer)) else {
        return (false, "BMC interface not configured in bmc.json".to_string());
    };
    let operstate = device.root().join("sys/class/net").join(iface).join("operstate");
    match std::fs::read_to_string(operstate) {
        Ok(state) if matches!(state.trim(), "up" | "unknown") => {}
        Ok(_) => return (false, format!("{iface} link is down")),
        Err(_) => return (false, format!("{iface} interface not found")),
    }
    if !commands
        .succeeds(&["ping", "-c", "1", "-W", "3", "-I", iface, peer], PING_TIMEOUT)
        .await
    {
        return (false, format!("{iface} peer {peer} unreachable"));
    }
    (true, String::new())
}

/// The BMC's Redis over TCP, as Python's BmcChecker reads it: a new connection for each read, then the SELECT of
/// STATE_DB and the HGETALL of SYSTEM_HEALTH_INFO. The swss-common C API has no read timeout, so this is a small Redis
/// client of its own: the connect and each socket call wait at most 5 s, as Python's timeouts, and the whole read at
/// most 10 s. Every read ends, and each check tries a new connection. (In Python, the SELECT of the DBConnector
/// constructor comes before setTimeout, so it has no limit.) The address resolution has no timeout of its own, as in
/// Python: when it takes longer, the check does not wait for it, and its thread stays until the system resolver
/// returns. A numeric address, as in every bmc.json in the tree, needs no resolution.
pub struct RedisBmcDb {
    port: u16,
    limit: Duration,
    resolve: Resolve,
}

/// Gives the socket addresses of a host and port.
pub type Resolve = fn(&str, u16) -> io::Result<Vec<SocketAddr>>;

fn resolve(host: &str, port: u16) -> io::Result<Vec<SocketAddr>> {
    Ok((host, port).to_socket_addrs()?.collect())
}

impl Default for RedisBmcDb {
    fn default() -> Self {
        Self::with_port(REDIS_PORT, READ_LIMIT)
    }
}

impl RedisBmcDb {
    /// `limit`: the longest wait of a whole read.
    pub fn with_port(port: u16, limit: Duration) -> Self {
        Self { port, limit, resolve }
    }

    pub fn with_resolver(self, resolve: Resolve) -> Self {
        Self { resolve, ..self }
    }
}

#[async_trait(?Send)]
impl BmcDb for RedisBmcDb {
    async fn system_health(&self, address: &str) -> Result<BTreeMap<String, String>, BmcDbError> {
        let (tx, rx) = tokio::sync::oneshot::channel();
        let (address, port, limit, resolve) = (address.to_string(), self.port, self.limit, self.resolve);
        // A thread, not a blocking task: a runtime waits for its blocking tasks at exit.
        std::thread::Builder::new()
            .name("bmc-redis".to_string())
            .spawn(move || {
                let _ = tx.send(read_system_health(&address, port, limit, resolve));
            })
            .map_err(|e| BmcDbError::Read(e.to_string()))?;
        match tokio::time::timeout(self.limit + RESOLVE_MARGIN, rx).await {
            Ok(Ok(result)) => result,
            Ok(Err(e)) => Err(BmcDbError::Read(e.to_string())),
            // Only the address resolution can still run: its thread ends when the system resolver returns.
            Err(_) => Err(BmcDbError::Connect(
                "the address of the BMC did not resolve in time".to_string(),
            )),
        }
    }
}

fn read_system_health(
    address: &str,
    port: u16,
    limit: Duration,
    resolve: Resolve,
) -> Result<BTreeMap<String, String>, BmcDbError> {
    let deadline = Instant::now() + limit;
    let connect = |e: io::Error| BmcDbError::Connect(io_message(&e));
    let target = resolve(address, port)
        .map_err(connect)?
        .into_iter()
        .next()
        .ok_or_else(|| BmcDbError::Connect(format!("no address for {address}")))?;
    let left = deadline.saturating_duration_since(Instant::now());
    if left.is_zero() {
        return Err(BmcDbError::Connect(NO_ANSWER.to_string()));
    }
    let stream = TcpStream::connect_timeout(&target, SOCKET_TIMEOUT.min(left)).map_err(connect)?;
    let mut redis = BufReader::new(Deadline { stream, deadline });
    // As Python's DBConnector constructor: a failed SELECT is a failed connection.
    match command(&mut redis, &["SELECT", STATE_DB_ID]).map_err(connect)? {
        Reply::Simple(_) => {}
        Reply::Error(e) => return Err(BmcDbError::Connect(e)),
        _ => return Err(BmcDbError::Connect("unexpected reply to SELECT".to_string())),
    }
    let read = |e: io::Error| BmcDbError::Read(io_message(&e));
    match command(&mut redis, &["HGETALL", SYSTEM_HEALTH_TABLE_NAME]).map_err(read)? {
        Reply::Array(items) => {
            let mut fields = BTreeMap::new();
            let mut items = items.into_iter();
            while let Some(field) = items.next() {
                match (field, items.next()) {
                    (Reply::Bulk(field), Some(Reply::Bulk(value))) => fields.insert(field, value),
                    _ => return Err(BmcDbError::Read("unexpected reply to HGETALL".to_string())),
                };
            }
            Ok(fields)
        }
        Reply::Error(e) => Err(BmcDbError::Read(e)),
        _ => Err(BmcDbError::Read("unexpected reply to HGETALL".to_string())),
    }
}

fn io_message(e: &io::Error) -> String {
    match e.kind() {
        io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut => NO_ANSWER.to_string(),
        _ => e.to_string(),
    }
}

/// A socket whose every read and write waits at most until the deadline, and at most SOCKET_TIMEOUT.
struct Deadline {
    stream: TcpStream,
    deadline: Instant,
}

impl Deadline {
    fn wait(&self) -> io::Result<Duration> {
        let left = self.deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(io::Error::from(io::ErrorKind::TimedOut));
        }
        Ok(left.min(SOCKET_TIMEOUT))
    }
}

impl Read for Deadline {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        self.stream.set_read_timeout(Some(self.wait()?))?;
        self.stream.read(buf)
    }
}

/// The parts of a Redis (RESP2) reply that SELECT and HGETALL give.
#[derive(Debug, PartialEq, Eq)]
enum Reply {
    Simple(String),
    Error(String),
    Integer(i64),
    Bulk(String),
    Nil,
    Array(Vec<Reply>),
}

/// The budget of one reply: its bytes on the wire, lines and strings together, and the memory of each parsed element of
/// a list. Far more than a health table, far less than the memory of a switch. Data from another host gets this
/// budget, so it limits both what healthd reads and about what it keeps.
const MAX_REPLY: usize = 16 << 20;
/// The memory of one parsed element of a list, which the element takes from the budget: on the wire, an element can
/// have only 3 bytes.
const ELEMENT: usize = std::mem::size_of::<Reply>();
/// The longest line of a reply (a type and a length, or a status), its CRLF included.
const MAX_LINE: usize = 64 << 10;
const MAX_DEPTH: usize = 2;

fn command(redis: &mut BufReader<Deadline>, args: &[&str]) -> io::Result<Reply> {
    let mut request = format!("*{}\r\n", args.len());
    for arg in args {
        request.push_str(&format!("${}\r\n{arg}\r\n", arg.len()));
    }
    let socket = redis.get_mut();
    socket.stream.set_write_timeout(Some(socket.wait()?))?;
    socket.stream.write_all(request.as_bytes())?;
    let mut budget = MAX_REPLY;
    read_reply(redis, 0, &mut budget)
}

fn protocol_error(what: &str) -> io::Error {
    io::Error::new(
        io::ErrorKind::InvalidData,
        format!("unexpected reply from Redis: {what}"),
    )
}

/// Reads one line, at most MAX_LINE bytes and at most what is left of `budget`.
fn read_line(reader: &mut impl BufRead, budget: &mut usize) -> io::Result<String> {
    let mut line = Vec::new();
    let limit = MAX_LINE.min(*budget) as u64;
    reader.by_ref().take(limit).read_until(b'\n', &mut line)?;
    if line.is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::UnexpectedEof,
            "the BMC closed the connection",
        ));
    }
    if !line.ends_with(b"\r\n") {
        return Err(protocol_error("a line without CRLF, or too long"));
    }
    *budget -= line.len();
    line.truncate(line.len() - 2);
    Ok(String::from_utf8_lossy(&line).into_owned())
}

/// A declared length, None for -1; a length larger than what is left of `budget` is an error.
fn read_length(text: &str, budget: usize) -> io::Result<Option<usize>> {
    let length: i64 = text.parse().map_err(|_| protocol_error("a bad length"))?;
    if length < 0 {
        return Ok(None);
    }
    usize::try_from(length)
        .ok()
        .filter(|n| *n <= budget)
        .map(Some)
        .ok_or_else(|| protocol_error("a reply too large"))
}

/// Reads one reply, which takes from `budget` every byte it has.
fn read_reply(reader: &mut impl BufRead, depth: usize, budget: &mut usize) -> io::Result<Reply> {
    let line = read_line(reader, budget)?;
    let (kind, rest) = line.split_at(line.chars().next().map_or(0, char::len_utf8));
    match kind {
        "+" => Ok(Reply::Simple(rest.to_string())),
        "-" => Ok(Reply::Error(rest.to_string())),
        ":" => rest
            .parse()
            .map(Reply::Integer)
            .map_err(|_| protocol_error("a bad integer")),
        "$" => {
            let Some(length) = read_length(rest, *budget)? else {
                return Ok(Reply::Nil);
            };
            // The string and its CRLF; the length is at most the budget, so this does not overflow.
            let size = length + 2;
            if size > *budget {
                return Err(protocol_error("a reply too large"));
            }
            *budget -= size;
            let mut data = vec![0; size];
            reader.read_exact(&mut data)?;
            if !data.ends_with(b"\r\n") {
                return Err(protocol_error("a bulk string without CRLF"));
            }
            data.truncate(length);
            Ok(Reply::Bulk(String::from_utf8_lossy(&data).into_owned()))
        }
        "*" if depth < MAX_DEPTH => {
            // Each element takes its memory and its bytes from the budget, so the budget bounds their count too.
            let Some(count) = read_length(rest, *budget / ELEMENT)? else {
                return Ok(Reply::Nil);
            };
            (0..count)
                .map(|_| {
                    *budget = budget
                        .checked_sub(ELEMENT)
                        .ok_or_else(|| protocol_error("a reply too large"))?;
                    read_reply(reader, depth + 1, budget)
                })
                .collect::<io::Result<_>>()
                .map(Reply::Array)
        }
        _ => Err(protocol_error(&line)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(bytes: &[u8]) -> io::Result<Reply> {
        let mut budget = MAX_REPLY;
        read_reply(&mut BufReader::new(bytes), 0, &mut budget)
    }

    #[test]
    fn a_line_without_its_end_in_the_limit_is_an_error() {
        let long = |n| format!("+{}\r\n", "a".repeat(n));
        assert!(parse(long(MAX_LINE - 3).as_bytes()).is_ok());
        assert!(parse(long(MAX_LINE - 2).as_bytes()).is_err());
        // Bytes with no end of line at all: at most the limit is read.
        let data = vec![b'a'; 2 * MAX_LINE];
        let mut reader = BufReader::new(&data[..]);
        let mut budget = MAX_REPLY;
        assert!(read_reply(&mut reader, 0, &mut budget).is_err());
        assert_eq!(budget, MAX_REPLY);
        assert_eq!(reader.fill_buf().unwrap().len() + reader.into_inner().len(), MAX_LINE);
    }

    #[test]
    fn a_reply_larger_than_its_budget_is_an_error() {
        let table = b"*4\r\n$4\r\npmon\r\n$3\r\nbad\r\n$8\r\ndatabase\r\n$0\r\n\r\n";
        let mut budget = table.len() + 4 * ELEMENT;
        assert!(read_reply(&mut BufReader::new(&table[..]), 0, &mut budget).is_ok());
        assert_eq!(budget, 0);
        let mut budget = table.len() + 4 * ELEMENT - 1;
        assert!(read_reply(&mut BufReader::new(&table[..]), 0, &mut budget).is_err());
        // A declared length larger than the budget is an error before any data is read.
        let mut budget = 100;
        assert!(read_reply(&mut BufReader::new(&b"$200\r\n"[..]), 0, &mut budget).is_err());
    }

    #[test]
    fn each_element_of_a_list_takes_the_memory_of_its_value_from_the_budget() {
        // 1000 empty statuses: 3 bytes each on the wire, but a parsed value each in memory.
        let count = 1000;
        let reply = format!("*{count}\r\n{}", "+\r\n".repeat(count));
        let mut budget = reply.len() + count * ELEMENT;
        assert!(read_reply(&mut BufReader::new(reply.as_bytes()), 0, &mut budget).is_ok());
        assert_eq!(budget, 0);
        let mut budget = reply.len() + count * ELEMENT - 1;
        assert!(read_reply(&mut BufReader::new(reply.as_bytes()), 0, &mut budget).is_err());
        // A count whose values do not fit is an error before any element is read.
        let mut budget = "*2\r\n".len() + ELEMENT;
        assert!(read_reply(&mut BufReader::new(&b"*2\r\n+\r\n+\r\n"[..]), 0, &mut budget).is_err());
        assert_eq!(budget, ELEMENT);
    }

    #[test]
    fn a_table_of_100000_fields_fits_the_budget() {
        let mut reply = String::from("*200000\r\n");
        for i in 0..100_000 {
            let field = format!("field{i}");
            reply.push_str(&format!("${}\r\n{field}\r\n$0\r\n\r\n", field.len()));
        }
        let Reply::Array(values) = parse(reply.as_bytes()).unwrap() else {
            panic!("not a list");
        };
        assert_eq!(values.len(), 200_000);
    }

    #[test]
    fn replies_of_select_and_hgetall() {
        assert_eq!(parse(b"+OK\r\n").unwrap(), Reply::Simple("OK".to_string()));
        assert_eq!(
            parse(b"-ERR DB index is out of range\r\n").unwrap(),
            Reply::Error("ERR DB index is out of range".to_string())
        );
        assert_eq!(parse(b":7\r\n").unwrap(), Reply::Integer(7));
        assert_eq!(parse(b"$-1\r\n").unwrap(), Reply::Nil);
        assert_eq!(parse(b"*0\r\n").unwrap(), Reply::Array(Vec::new()));
        assert_eq!(
            parse(b"*2\r\n$4\r\npmon\r\n$6\r\na\r\nb\xffc\r\n").unwrap(),
            Reply::Array(vec![
                Reply::Bulk("pmon".to_string()),
                Reply::Bulk("a\r\nb\u{fffd}c".to_string())
            ])
        );
    }

    #[test]
    fn a_broken_reply_is_an_error() {
        for bad in [
            &b""[..],
            b"+OK",
            b"+OK\n",
            b"?x\r\n",
            b":x\r\n",
            b"$x\r\n",
            b"$3\r\nab\r\n",
            b"$2\r\nabcd",
            b"$99999999999\r\n",
            b"*2\r\n$1\r\na\r\n",
            b"*1\r\n*1\r\n*1\r\n:1\r\n",
        ] {
            assert!(parse(bad).is_err(), "{:?}", String::from_utf8_lossy(bad));
        }
    }
}
