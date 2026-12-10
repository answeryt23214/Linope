//! End-to-end native executable tests, including actual pipes and HTTP sockets.
use serde_json::{Value, json};
use std::{
    io::{BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Child, ChildStdin, Command, Stdio},
    sync::{Arc, Mutex, mpsc},
    time::Duration,
};
const BINARY: &str = env!("CARGO_BIN_EXE_linope-kernel");
const PEER: &str = env!("CARGO_BIN_EXE_linope-kernel-test-peer");
struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "linope-session-{}",
            linope_kernel::resource::lease::random_hex(12)
        ));
        std::fs::create_dir_all(path.join("capability")).unwrap();
        Self(path)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
fn table(root: &Path, mode: &str) {
    let entry = |mode: &str| json!({"argv":[PEER,mode],"resources":[{"kind":"memory","identity":{"scope":"chat"}}],"settings":{},"changes":["space","scope"]});
    std::fs::write(
        root.join("capability/programs.json"),
        serde_json::to_vec(&json!({"test.peer":entry(mode),"test.other":entry("echo")})).unwrap(),
    )
    .unwrap();
}
struct Session {
    child: Child,
    input: Option<ChildStdin>,
    events: mpsc::Receiver<Value>,
    seen: Vec<Value>,
    sequence: u64,
    diagnostics: Arc<Mutex<String>>,
}
impl Session {
    fn new(root: &Path) -> Self {
        let mut command = Command::new(BINARY);
        command
            .arg("server")
            .current_dir(root)
            .env("LINOPE_ROOT", root)
            .env("PATH", "")
            .env("LINOPE_KERNEL", BINARY)
            .env("LINOPE_SANDBOX_GATE", json!([PEER, "gate"]).to_string())
            .env("LINOPE_MODEL_DRIVER", json!([PEER, "provider"]).to_string())
            .env("LINOPE_PYTHON", "nonexistent-python")
            .env(
                "PYTHONPATH",
                Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap(),
            )
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        linope_kernel::environment::compute::hide_window(&mut command);
        let mut child = command.spawn().unwrap();
        let input = child.stdin.take().unwrap();
        let output = child.stdout.take().unwrap();
        let stderr = child.stderr.take().unwrap();
        let (tx, events) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(output).lines().map_while(Result::ok) {
                let value: Value =
                    serde_json::from_str(&line).expect("stdout must contain only JSON");
                if tx.send(value).is_err() {
                    break;
                }
            }
        });
        let diagnostics = Arc::new(Mutex::new(String::new()));
        let log = diagnostics.clone();
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stderr);
            let mut text = String::new();
            let _ = reader.read_to_string(&mut text);
            *log.lock().unwrap() = text;
        });
        let mut session = Self {
            child,
            input: Some(input),
            events,
            seen: Vec::new(),
            sequence: 0,
            diagnostics,
        };
        assert_eq!(session.next()["kind"], "session.started");
        session
    }
    fn next(&mut self) -> Value {
        let event = self
            .events
            .recv_timeout(Duration::from_secs(15))
            .unwrap_or_else(|error| panic!("{error}: {}", self.diagnostics.lock().unwrap()));
        assert_eq!(event["version"], 1);
        let seq = event["seq"].as_u64().unwrap();
        assert!(seq > self.sequence);
        self.sequence = seq;
        self.seen.push(event.clone());
        event
    }
    fn request(&mut self, text: &str) -> Value {
        let id = format!("call-{}", self.seen.len());
        writeln!(
            self.input.as_mut().unwrap(),
            "{}",
            json!({"command":text,"id":id})
        )
        .unwrap();
        self.input.as_mut().unwrap().flush().unwrap();
        loop {
            let event = self.next();
            if event["request_id"] == id
                && [Some("command.completed"), Some("command.failed")]
                    .contains(&event["kind"].as_str())
            {
                return event;
            }
        }
    }
    fn ok(&mut self, text: &str) -> Value {
        let event = self.request(text);
        assert_eq!(event["kind"], "command.completed", "{event}");
        event["data"]["value"].clone()
    }
    fn close(&mut self) {
        writeln!(
            self.input.as_mut().unwrap(),
            "{}",
            json!({"command":"exit"})
        )
        .unwrap();
        self.input.as_mut().unwrap().flush().unwrap();
        loop {
            if self.next()["kind"] == "session.closed" {
                break;
            }
        }
        assert!(self.child.wait().unwrap().success());
    }
}
impl Drop for Session {
    fn drop(&mut self) {
        if matches!(self.child.try_wait(), Ok(None)) {
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
    }
}

#[test]
fn native_session_accepts_commands_and_has_no_python_dependency() {
    let temp = Temp::new();
    table(&temp.0, "echo");
    let mut session = Session::new(&temp.0);
    assert_eq!(session.ok("list"), json!([]));
    session.ok("create note.txt");
    assert!(temp.0.join("note.txt").is_file());
    assert_eq!(session.ok("memory backend")["backend"], "memory");
    session.ok("model cores 2");
    session.close();
}
#[test]
fn actual_native_peer_supports_ping_load_and_resource_cleanup() {
    let temp = Temp::new();
    table(&temp.0, "echo");
    let mut session = Session::new(&temp.0);
    let start = session.ok("process start test.peer --ping");
    let pid = start["processes"][0]["pid"].as_i64().unwrap();
    assert_eq!(session.ok(&format!("ping {pid}"))["event"], "pong");
    assert_eq!(
        session.ok(&format!("load tool {pid} -- {{\"x\":1}}")),
        json!({"x":1})
    );
    let page = session.ok(&format!("show {pid}"));
    assert!(session.seen.iter().any(|event| event["kind"] == "task.step"
        && event["pid"] == pid
        && event["data"]["pc"] == "wait_tool"));
    assert_eq!(page["facts"]["pid"], pid);
    assert_eq!(page["memory"]["items"][0]["kind"], "tool");
    session.close();
    let ledger: Value =
        serde_json::from_slice(&std::fs::read(temp.0.join(".linope/processes.json")).unwrap())
            .unwrap();
    assert!(
        ledger["records"]
            .as_array()
            .unwrap()
            .iter()
            .all(|r| r["status"] == "closed")
    );
    assert!(!linope_kernel::process::process_manager::liveness::process_matches(pid, ""));
}
#[test]
fn reverse_commands_do_not_deadlock_the_pipe_reader() {
    let temp = Temp::new();
    table(&temp.0, "reverse");
    let mut session = Session::new(&temp.0);
    let pid = session.ok("process start test.peer")["processes"][0]["pid"]
        .as_i64()
        .unwrap();
    let result = session.ok(&format!("load tool {pid} -- run reverse command"));
    assert_eq!(result[0]["pid"], pid);
    session.close();
}
#[test]
fn fragmented_ready_and_late_pong_do_not_become_load_results() {
    for mode in ["fragmented", "mixed"] {
        let temp = Temp::new();
        table(&temp.0, mode);
        let mut session = Session::new(&temp.0);
        let pid = session.ok("process start test.peer")["processes"][0]["pid"]
            .as_i64()
            .unwrap();
        assert_eq!(session.ok(&format!("load tool {pid} -- actual")), "actual");
        if mode == "mixed" {
            assert!(
                session
                    .seen
                    .iter()
                    .any(|e| e["kind"] == "capability.notice")
            );
        }
        session.close();
    }
}
#[test]
fn broken_peer_closes_its_ledger_and_returns_a_correlated_error() {
    for mode in ["die", "bad-json"] {
        let temp = Temp::new();
        table(&temp.0, mode);
        let mut session = Session::new(&temp.0);
        let pid = session.ok("process start test.peer")["processes"][0]["pid"]
            .as_i64()
            .unwrap();
        let failed = session.request(&format!("load tool {pid} -- fail"));
        assert_eq!(failed["kind"], "command.failed");
        let list = session.ok("list");
        assert_eq!(list[0]["status"], "closed");
        session.close();
    }
}
#[test]
fn shared_memory_prompt_loading_services_and_once_are_integrated() {
    let temp = Temp::new();
    table(&temp.0, "echo");
    std::fs::write(temp.0.join("prompt.md"), "rules").unwrap();
    let mut session = Session::new(&temp.0);
    let created = session.ok("process start test.peer --count 2 --share memory");
    let a = created["processes"][0]["pid"].as_i64().unwrap();
    let b = created["processes"][1]["pid"].as_i64().unwrap();
    session.ok(&format!("load tool {a} forever -- prompt.md"));
    assert_eq!(
        session.ok(&format!("show {b}"))["memory"]["system"],
        "rules"
    );
    session.ok(&format!("service start {a} {b}"));
    let failure = session.request(&format!("service start {a} {a}"));
    assert_eq!(failure["kind"], "command.failed");
    let once = session.ok("process start test.other --once")["processes"][0]["pid"]
        .as_i64()
        .unwrap();
    session.ok(&format!("load tool {once} -- once"));
    assert_eq!(
        session
            .ok("list")
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["pid"] == once)
            .unwrap()["status"],
        "closed"
    );
    session.close();
}
#[test]
fn two_native_model_cores_use_the_provider_protocol_and_stream_notices() {
    let temp = Temp::new();
    table(&temp.0, "echo");
    let mut session = Session::new(&temp.0);
    session.ok("model cores 2");
    assert_eq!(session.ok("model use model.test")["cores"], 2);
    assert_eq!(
        session.ok("model run -- native response"),
        "native response"
    );
    assert!(session.seen.iter().any(|e| e["kind"] == "model.delta"));
    assert!(
        session
            .seen
            .iter()
            .any(|e| e["kind"] == "model.reasoning.delta")
    );
    session.close();
}
#[test]
fn malformed_requests_do_not_end_the_session() {
    let temp = Temp::new();
    table(&temp.0, "echo");
    let mut session = Session::new(&temp.0);
    writeln!(session.input.as_mut().unwrap(), "not-json").unwrap();
    session.input.as_mut().unwrap().flush().unwrap();
    assert_eq!(session.next()["kind"], "command.failed");
    session.ok("list");
    session.close();
}
#[test]
fn one_shot_commands_work_from_an_unrelated_working_directory() {
    let temp = Temp::new();
    table(&temp.0, "echo");
    let result = Command::new(BINARY)
        .args(["create", "different.txt"])
        .current_dir(&temp.0)
        .env("LINOPE_ROOT", &temp.0)
        .env("LINOPE_PYTHON", "nonexistent-python")
        .env("PATH", "")
        .output()
        .unwrap();
    assert!(result.status.success());
    let value: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(value["ok"], true);
    assert!(temp.0.join("different.txt").is_file());
    let failed = Command::new(BINARY)
        .arg("unknown")
        .current_dir(&temp.0)
        .env("LINOPE_ROOT", &temp.0)
        .output()
        .unwrap();
    assert_eq!(failed.status.code(), Some(2));
}

fn peer(mode: &str, timeout: f64) -> linope_kernel::process::process_manager::CapabilityProcess {
    use linope_kernel::{
        environment::{HostExecutionPolicy, KernelEnvironment, ProcessEnvironment},
        process::{
            process_creat::{activation::ProcessActivation, instances::CapabilityDefinition},
            process_manager::CapabilityProcess,
        },
    };
    let cwd = std::env::current_dir().unwrap();
    let (child, input, frames) =
        CapabilityProcess::spawn(&[PEER.into(), mode.into()], &cwd, &cwd).unwrap();
    let pid = child.id() as i64;
    let policy = HostExecutionPolicy {
        startup_timeout_seconds: timeout,
        graceful_shutdown_timeout_seconds: 0.05,
        ..Default::default()
    };
    let room=KernelEnvironment::build(ProcessEnvironment::current(pid,"test.peer",&cwd).unwrap(),policy,json!({"mode":"workspace-write","cwd":cwd,"roots":[cwd],"writable_roots":[cwd],"temp_root":std::env::temp_dir()}),&[]).unwrap();
    CapabilityProcess::new(
        child,
        input,
        frames,
        ProcessActivation {
            definition: CapabilityDefinition {
                instance_id: "test.peer".into(),
                module_paths: vec![],
                entrypoint: "load".into(),
                argv: vec![PEER.into(), mode.into()],
                secret_names: vec![],
            },
            pid,
            grants: vec![],
            settings: Default::default(),
            room,
        },
    )
}

#[test]
fn startup_timeout_kills_the_child_and_threaded_replies_are_demultiplexed() {
    let mut silent = peer("silent", 0.05);
    let pid = silent.pid();
    assert!(silent.open_program().is_err());
    silent.stop().unwrap();
    assert!(!linope_kernel::process::process_manager::liveness::process_matches(pid, ""));
    let mut process = peer("threaded", 1.);
    process.open_program().unwrap();
    assert!(process.accepts_threads);
    process
        .begin_exchange(&json!({"operation":"load","thread":"a","body":"one"}))
        .unwrap();
    process
        .begin_exchange(&json!({"operation":"load","thread":"b","body":"two"}))
        .unwrap();
    assert_eq!(
        process
            .next_for("a", false, Duration::from_secs(2))
            .unwrap()
            .unwrap()["event"],
        "notice"
    );
    assert_eq!(
        process
            .next_for("a", false, Duration::from_secs(2))
            .unwrap()
            .unwrap()["result"],
        "one"
    );
    process.end_exchange();
    assert_eq!(process.exchanges, 1);
    assert_eq!(
        process
            .next_for("b", false, Duration::from_secs(2))
            .unwrap()
            .unwrap()["result"],
        "two"
    );
    process.end_exchange();
    assert_eq!(process.exchanges, 0);
    process.stop().unwrap();
    let mut single = peer("echo", 1.);
    single.open_program().unwrap();
    single
        .begin_exchange(&json!({"operation":"load","thread":"a","body":"one"}))
        .unwrap();
    assert!(
        single
            .begin_exchange(&json!({"operation":"load","thread":"b","body":"two"}))
            .is_err()
    );
    single.stop().unwrap();
}

#[test]
fn wrong_pong_does_not_answer_and_a_bad_request_does_not_close_other_processes() {
    let temp = Temp::new();
    table(&temp.0, "wrong-pong");
    let mut session = Session::new(&temp.0);
    let a = session.ok("process start test.peer")["processes"][0]["pid"]
        .as_i64()
        .unwrap();
    let b = session.ok("process start test.other --once")["processes"][0]["pid"]
        .as_i64()
        .unwrap();
    assert_eq!(
        session.request(&format!("ping {a}"))["data"]["error"]["message"],
        "process_not_responding"
    );
    for bad in [
        "load tool -- x".to_owned(),
        format!("load tool {} -- x", a.to_string().chars().next().unwrap()),
        "load tool 999999999 -- x".to_owned(),
        "load message -- x".to_owned(),
        "service start 999999999".to_owned(),
        "service load word -- x".to_owned(),
    ] {
        assert_eq!(session.request(&bad)["kind"], "command.failed");
    }
    session.ok(&format!("ping {b}"));
    assert_eq!(
        session
            .ok("list")
            .as_array()
            .unwrap()
            .iter()
            .find(|row| row["pid"] == b)
            .unwrap()["status"],
        "ready"
    );
    assert_eq!(
        session.ok(&format!("load tool {b} -- unchanged string")),
        "unchanged string"
    );
    session.ok(&format!("load tool {a} -- still alive"));
    session.close();
}

#[test]
fn prompt_order_replacement_addresses_and_tool_memory_match_the_old_commands() {
    let temp = Temp::new();
    table(&temp.0, "echo");
    std::fs::write(temp.0.join("one.md"), "alpha").unwrap();
    std::fs::write(temp.0.join("two.md"), "beta").unwrap();
    let mut session = Session::new(&temp.0);
    let pid = session.ok("process start test.peer")["processes"][0]["pid"]
        .as_i64()
        .unwrap();
    session.ok(&format!("load tool {pid} forever -- one.md"));
    session.ok(&format!("load tool {pid} fe -- two.md"));
    assert_eq!(
        session.ok(&format!("show {pid}"))["memory"]["system"],
        "alpha\n\nbeta"
    );
    session.ok(&format!("load tool {pid} forever -- 1 two.md"));
    assert_eq!(
        session.ok(&format!("show {pid}"))["memory"]["system"],
        "beta\n\nalpha"
    );
    session.ok(&format!("load tool {pid} for 1hour -- one.md !"));
    assert_eq!(
        session.ok(&format!("show {pid}"))["memory"]["system"],
        "alpha"
    );
    assert_eq!(session.ok(&format!("load tool {pid} -- two.md")), "two.md");
    assert_eq!(
        session.request(&format!("load tool {pid} forever -- missing.md"))["kind"],
        "command.failed"
    );
    session.ok(&format!("load tool {pid} with model -- question"));
    let page = session.ok(&format!("show {pid}"));
    let dialogue: Vec<_> = page["memory"]["items"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|row| row["kind"] != "system")
        .collect();
    assert_eq!(
        dialogue
            .iter()
            .map(|row| row["kind"].as_str().unwrap())
            .collect::<Vec<_>>(),
        vec!["tool", "user", "model"]
    );
    assert_eq!(
        session.ok(&format!("show {pid} message/0"))["memory"]["items"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        session.request(&format!("load tool {pid} with model bogus/0 -- refused"))["kind"],
        "command.failed"
    );
    let ledger = std::fs::read_to_string(temp.0.join(".linope/processes.json")).unwrap();
    assert!(!ledger.contains("alpha"));
    assert!(!ledger.contains("question"));
    assert!(
        !session
            .ok(&format!("trace {pid}"))
            .as_array()
            .unwrap()
            .is_empty()
    );
    session.close();
}

#[test]
fn eof_releases_processes_and_secret_copies_without_requiring_exit() {
    let temp = Temp::new();
    table(&temp.0, "echo");
    let mut session = Session::new(&temp.0);
    session.ok("create secrets.env -- PRIVATE_KEY=private-value");
    session.ok("load env secrets.env");
    let pid =
        session.ok("process start test.peer --env-file secrets.env --env PRIVATE_KEY")["processes"]
            [0]["pid"]
            .as_i64()
            .unwrap();
    let copy = temp.0.join(".linope/secrets").join(pid.to_string());
    assert!(copy.is_file());
    session.input.take();
    assert!(session.child.wait().unwrap().success());
    assert!(!copy.exists());
    assert!(!linope_kernel::process::process_manager::liveness::process_matches(pid, ""));
}

#[test]
fn http_command_reports_its_port_and_keeps_serving_until_session_exit() {
    use std::net::TcpStream;
    let temp = Temp::new();
    table(&temp.0, "echo");
    let mut session = Session::new(&temp.0);
    let address = session.ok("resource serve --port 0");
    let port = address["port"].as_u64().unwrap() as u16;
    assert_ne!(port, 0);
    let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    write!(
        stream,
        "GET /resources/aa HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
    )
    .unwrap();
    let mut response = String::new();
    stream.read_to_string(&mut response).unwrap();
    assert!(response.starts_with("HTTP/1.1 404"));
    assert_eq!(
        session.request("resource serve --port 0")["kind"],
        "command.failed"
    );
    session.ok("list");
    session.close();
    assert!(!temp.0.join(".linope/http-server.json").exists());
}

#[test]
#[ignore = "External Python capability runtime; set LINOPE_TEST_PYTHON and use --include-ignored"]
fn python_conversation_and_file_tool_use_the_native_kernel_end_to_end() {
    let python = std::env::var("LINOPE_TEST_PYTHON").expect("LINOPE_TEST_PYTHON");
    let project = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
    let temp = Temp::new();
    let entry = |path: &str, resources: Value| json!({"argv":[python,"-m","capability.program",project.join(path)],"module_paths":[project.join(path)],"resources":resources,"settings":{},"changes":[]});
    let catalog = json!({"context_scheduler":entry("capability/context_scheduler/seat_plugin.py",json!([{"kind":"memory","identity":{"scope":"chat"}}])),"tools.read":entry("capability/tools/agent_tools/file_tools/read_plugin.py",json!([{"kind":"tool","identity":{"id":"tools.read"}},{"kind":"sandbox","identity":{"root":"workspace"},"call_params":{"mode":"workspace-write","scope":"host"}}]))});
    std::fs::write(
        temp.0.join("capability/programs.json"),
        serde_json::to_vec(&catalog).unwrap(),
    )
    .unwrap();
    std::fs::write(temp.0.join("note.txt"), "native conversation answer 中文").unwrap();
    let mut session = Session::new(&temp.0);
    session.ok("model use model.test");
    let pid = session.ok("process start context_scheduler")["processes"][0]["pid"]
        .as_i64()
        .unwrap();
    let result = session.ok(&format!("load tool {pid} with model -- read the notes"));
    assert!(
        result
            .as_str()
            .unwrap()
            .contains("native conversation answer 中文"),
        "{result}"
    );
    assert!(session.seen.iter().any(|e| e["kind"] == "model.delta"));
    assert_eq!(
        session.ok(&format!("show {pid}"))["memory"]["items"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|row| row["kind"] == "model")
            .count(),
        1
    );
    session.close();
}
