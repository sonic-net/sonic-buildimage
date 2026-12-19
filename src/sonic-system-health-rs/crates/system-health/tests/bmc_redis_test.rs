//! The read of the BMC's SYSTEM_HEALTH_INFO over TCP: against a redis-server where one is installed, and against
//! stand-in servers that answer late or not at all.

use std::future::Future;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use swss_common::{CxxString, DbConnector};
use system_health::bmc::{BmcDb, BmcDbError, RedisBmcDb};

/// The tests take TCP ports, so they run one at a time: a port that one test found free, another could take.
static PORTS: Mutex<()> = Mutex::new(());

fn one_at_a_time() -> MutexGuard<'static, ()> {
    PORTS.lock().unwrap_or_else(|e| e.into_inner())
}

fn block_on<F: Future>(test: F) -> F::Output {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(test)
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port()
}

fn read(port: u16, limit: Duration) -> Result<Vec<(String, String)>, BmcDbError> {
    let table = block_on(RedisBmcDb::with_port(port, limit).system_health("127.0.0.1"))?;
    Ok(table.into_iter().collect())
}

fn fields(pairs: &[(&str, &str)]) -> Vec<(String, String)> {
    pairs.iter().map(|(f, v)| (f.to_string(), v.to_string())).collect()
}

struct RedisServer(Child);

impl Drop for RedisServer {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

/// A redis-server on `port` with `args`, or None when none is installed.
fn redis_server(port: u16, args: &[&str]) -> Option<RedisServer> {
    let port_arg = port.to_string();
    let child = Command::new("redis-server")
        .args([
            "--port",
            &port_arg,
            "--bind",
            "127.0.0.1",
            "--save",
            "",
            "--appendonly",
            "no",
        ])
        .args(args)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let server = RedisServer(child);
    let end = Instant::now() + Duration::from_secs(10);
    while TcpStream::connect(("127.0.0.1", port)).is_err() {
        assert!(Instant::now() < end, "redis-server did not start");
        std::thread::sleep(Duration::from_millis(50));
    }
    Some(server)
}

#[test]
fn reads_the_table_of_the_bmc() {
    let _ports = one_at_a_time();
    let port = free_port();
    let Some(_server) = redis_server(port, &[]) else {
        eprintln!("skipped: no redis-server");
        return;
    };
    let db = DbConnector::new_tcp(6, "127.0.0.1", port, 1000).unwrap();
    for (field, value) in [("summary", "Not OK"), ("pmon", "pmon is not running"), ("database", "")] {
        db.hset("SYSTEM_HEALTH_INFO", field, &CxxString::new(value)).unwrap();
    }
    // Another STATE_DB table and another database are not read.
    db.hset("FAN_INFO|fan1", "presence", &CxxString::new("True")).unwrap();
    DbConnector::new_tcp(0, "127.0.0.1", port, 1000)
        .unwrap()
        .hset("SYSTEM_HEALTH_INFO", "other", &CxxString::new("x"))
        .unwrap();
    assert_eq!(
        read(port, Duration::from_secs(10)),
        Ok(fields(&[
            ("database", ""),
            ("pmon", "pmon is not running"),
            ("summary", "Not OK")
        ]))
    );
    // A missing table reads as empty, as in Python.
    db.del("SYSTEM_HEALTH_INFO").unwrap();
    assert_eq!(read(port, Duration::from_secs(10)), Ok(Vec::new()));
}

#[test]
fn a_redis_error_is_reported_with_its_step() {
    let _ports = one_at_a_time();
    let port = free_port();
    // Without STATE_DB the SELECT fails: in Python, the DBConnector constructor fails, a connection error.
    let Some(server) = redis_server(port, &["--databases", "2"]) else {
        eprintln!("skipped: no redis-server");
        return;
    };
    assert_eq!(
        read(port, Duration::from_secs(10)),
        Err(BmcDbError::Connect("ERR DB index is out of range".to_string()))
    );
    drop(server);
    let _server = redis_server(port, &[]).expect("redis-server did not start again");
    DbConnector::new_tcp(6, "127.0.0.1", port, 1000)
        .unwrap()
        .set("SYSTEM_HEALTH_INFO", &CxxString::new("not a hash"))
        .unwrap();
    match read(port, Duration::from_secs(10)) {
        Err(BmcDbError::Read(message)) => assert!(message.starts_with("WRONGTYPE"), "{message}"),
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_closed_port_is_a_connection_error() {
    let _ports = one_at_a_time();
    match read(free_port(), Duration::from_secs(10)) {
        Err(BmcDbError::Connect(message)) => assert!(message.contains("refused"), "{message}"),
        other => panic!("{other:?}"),
    }
}

/// What a stand-in server does with one connection.
#[derive(Clone)]
enum Conduct {
    /// Keeps the connection open and answers nothing.
    Silent,
    /// Answers each request with the next reply, then keeps the connection open.
    Replies(Vec<&'static [u8]>),
    /// Answers the first request with the first reply, then sends the second one byte at a time, every 100 ms.
    Slow(&'static [u8], &'static [u8]),
}

/// A stand-in Redis that treats its connections in order as `conducts` says (the last one for the rest), and keeps
/// every connection open until dropped.
struct StandIn {
    port: u16,
    stop: Arc<AtomicBool>,
    open: Arc<Mutex<Vec<TcpStream>>>,
}

impl StandIn {
    fn new(conducts: Vec<Conduct>) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        listener.set_nonblocking(true).unwrap();
        let port = listener.local_addr().unwrap().port();
        let (stop, open) = (Arc::new(AtomicBool::new(false)), Arc::new(Mutex::new(Vec::new())));
        let (thread_stop, thread_open) = (stop.clone(), open.clone());
        std::thread::spawn(move || {
            let mut index = 0;
            while !thread_stop.load(Ordering::Relaxed) {
                let Ok((stream, _)) = listener.accept() else {
                    std::thread::sleep(Duration::from_millis(10));
                    continue;
                };
                stream.set_nonblocking(false).unwrap();
                let conduct = conducts[index.min(conducts.len() - 1)].clone();
                index += 1;
                thread_open.lock().unwrap().push(stream.try_clone().unwrap());
                let stop = thread_stop.clone();
                std::thread::spawn(move || serve(stream, conduct, &stop));
            }
        });
        Self { port, stop, open }
    }

    fn connections(&self) -> usize {
        self.open.lock().unwrap().len()
    }
}

fn serve(mut stream: TcpStream, conduct: Conduct, stop: &AtomicBool) {
    let mut request = [0u8; 512];
    match conduct {
        Conduct::Silent => {}
        Conduct::Replies(replies) => {
            for reply in replies {
                if !matches!(stream.read(&mut request), Ok(n) if n > 0) || stream.write_all(reply).is_err() {
                    return;
                }
            }
        }
        Conduct::Slow(first, second) => {
            if !matches!(stream.read(&mut request), Ok(n) if n > 0) || stream.write_all(first).is_err() {
                return;
            }
            let _ = stream.read(&mut request);
            for byte in second {
                if stop.load(Ordering::Relaxed) || stream.write_all(&[*byte]).is_err() {
                    return;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        }
    }
}

impl Drop for StandIn {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        for stream in self.open.lock().unwrap().drain(..) {
            let _ = stream.shutdown(std::net::Shutdown::Both);
        }
    }
}

const OK: &[u8] = b"+OK\r\n";
const TABLE: &[u8] = b"*4\r\n$8\r\ndatabase\r\n$0\r\n\r\n$4\r\npmon\r\n$19\r\npmon is not running\r\n";
const NO_ANSWER: &str = "the BMC did not answer in time";

/// Reads with `limit`, and checks that the read ends in time.
fn read_in_time(port: u16, limit: Duration) -> Result<Vec<(String, String)>, BmcDbError> {
    let started = Instant::now();
    let result = read(port, limit);
    assert!(
        started.elapsed() < limit + Duration::from_secs(1),
        "{:?}",
        started.elapsed()
    );
    result
}

#[test]
fn a_bmc_that_does_not_answer_is_an_error_at_either_step() {
    let _ports = one_at_a_time();
    let limit = Duration::from_millis(300);
    // No answer to the SELECT: in Python, the DBConnector constructor, a connection error.
    let silent = StandIn::new(vec![Conduct::Silent]);
    assert_eq!(
        read_in_time(silent.port, limit),
        Err(BmcDbError::Connect(NO_ANSWER.to_string()))
    );
    let after_select = StandIn::new(vec![Conduct::Replies(vec![OK])]);
    assert_eq!(
        read_in_time(after_select.port, limit),
        Err(BmcDbError::Read(NO_ANSWER.to_string()))
    );
}

#[test]
fn a_slow_answer_ends_at_the_limit() {
    let _ports = one_at_a_time();
    // Every byte comes before a socket timeout would end the read, but not the whole answer before the limit.
    let slow = StandIn::new(vec![Conduct::Slow(OK, TABLE)]);
    assert_eq!(
        read_in_time(slow.port, Duration::from_millis(600)),
        Err(BmcDbError::Read(NO_ANSWER.to_string()))
    );
}

#[test]
fn the_bmc_is_read_again_while_earlier_reads_stay_unanswered() {
    let _ports = one_at_a_time();
    let limit = Duration::from_millis(300);
    let bmc = StandIn::new(vec![
        Conduct::Silent,
        Conduct::Silent,
        Conduct::Silent,
        Conduct::Silent,
        Conduct::Silent,
        Conduct::Replies(vec![OK, TABLE]),
    ]);
    for _ in 0..5 {
        assert_eq!(
            read_in_time(bmc.port, limit),
            Err(BmcDbError::Connect(NO_ANSWER.to_string()))
        );
    }
    // The server still holds the five connections it never answered; the next read gets the table at once.
    assert_eq!(bmc.connections(), 5);
    assert_eq!(
        read_in_time(bmc.port, limit),
        Ok(fields(&[("database", ""), ("pmon", "pmon is not running")]))
    );
}

#[test]
fn an_unexpected_reply_is_an_error_at_its_step() {
    let _ports = one_at_a_time();
    let limit = Duration::from_secs(5);
    let not_ok = StandIn::new(vec![Conduct::Replies(vec![b"*0\r\n"])]);
    assert_eq!(
        read_in_time(not_ok.port, limit),
        Err(BmcDbError::Connect("unexpected reply to SELECT".to_string()))
    );
    // An odd number of strings, and a value that is not a string.
    for table in [
        &b"*3\r\n$1\r\na\r\n$0\r\n\r\n$1\r\nb\r\n"[..],
        b"*2\r\n$1\r\na\r\n:1\r\n",
        b":1\r\n",
    ] {
        let bad_table = StandIn::new(vec![Conduct::Replies(vec![OK, table])]);
        assert_eq!(
            read_in_time(bad_table.port, limit),
            Err(BmcDbError::Read("unexpected reply to HGETALL".to_string()))
        );
    }
}

#[test]
fn a_slow_address_resolution_ends_at_the_limit() {
    let _ports = one_at_a_time();
    let limit = Duration::from_millis(300);
    let db = RedisBmcDb::with_port(free_port(), limit).with_resolver(|_, _| {
        std::thread::sleep(Duration::from_secs(3));
        Err(std::io::Error::other("resolved too late"))
    });
    let started = Instant::now();
    assert_eq!(
        block_on(db.system_health("bmc.example")),
        Err(BmcDbError::Connect(
            "the address of the BMC did not resolve in time".to_string()
        ))
    );
    assert!(
        started.elapsed() < limit + Duration::from_secs(1),
        "{:?}",
        started.elapsed()
    );
}
