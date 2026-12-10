//! Development-only native peer/provider/policy fixture. Never built by default.
use serde_json::{Value, json};
use std::io::{self, BufRead, Read, Write};
fn write(frame: Value) {
    println!("{frame}");
    io::stdout().flush().unwrap();
}
fn main() {
    let mode = std::env::args().nth(1).unwrap_or("echo".into());
    if mode == "gate" {
        let mut text = String::new();
        io::stdin().read_to_string(&mut text).unwrap();
        let request: Value = serde_json::from_str(&text).unwrap();
        let cwd = request["request"]["cwd"].as_str().unwrap_or(".");
        let mode = request["request"]["mode"]
            .as_str()
            .unwrap_or("workspace-write");
        write(
            json!({"version":1,"mode":mode,"scope":request["request"]["scope"].as_str().unwrap_or("host"),"cwd":cwd,"roots":[cwd],"writable_roots":if mode=="read-only"{json!([])}else{json!([cwd])},"temp_root":std::env::temp_dir()}),
        );
        return;
    }
    let mut input = io::stdin().lock();
    let mut line = String::new();
    input.read_line(&mut line).unwrap();
    let startup: Value = serde_json::from_str(&line).unwrap();
    if mode == "provider" {
        if startup["operation"] == "resolve" {
            write(
                json!({"event":"result","result":{"capability":startup["capability"],"card_id":"test","provider":"native-fixture","model":"fixture-model","context_limit":4096,"call_params":{},"api_key_env":"","env_file":startup["env_file"]}}),
            );
            return;
        }
        let body = &startup["body"];
        let answer = if let Some(messages) = body["messages"].as_array() {
            let last = messages
                .last()
                .and_then(|m| m["content"].as_str())
                .unwrap_or("");
            if let Ok(page) = serde_json::from_str::<Value>(last) {
                if page["command"]
                    .as_str()
                    .is_some_and(|s| s.starts_with("process start tools.read"))
                {
                    let result: Value =
                        serde_json::from_str(page["result"].as_str().unwrap()).unwrap();
                    format!(
                        "load tool {} -- {{\"file_path\":\"note.txt\"}}",
                        result["processes"][0]["pid"]
                    )
                } else {
                    format!("File answer: {}", page["result"].as_str().unwrap_or(""))
                }
            } else {
                "process start tools.read".into()
            }
        } else {
            body.as_str().unwrap_or("answer").to_owned()
        };
        write(json!({"event":"notice","notice":{"kind":"model.delta","text":"stream"}}));
        write(
            json!({"event":"notice","notice":{"kind":"model.reasoning.delta","text":"reasoning"}}),
        );
        write(json!({"event":"result","result":answer}));
        return;
    }
    let pid = startup["activation"]["pid"].as_i64().unwrap();
    if mode == "silent" {
        std::thread::sleep(std::time::Duration::from_secs(20));
        return;
    }
    let ready = json!({"event":"ready","pid":pid,"threads":mode=="threaded"}).to_string();
    if mode == "fragmented" {
        let half = ready.len() / 2;
        print!("{}", &ready[..half]);
        io::stdout().flush().unwrap();
        std::thread::sleep(std::time::Duration::from_millis(10));
        println!("{}", &ready[half..]);
        io::stdout().flush().unwrap();
    } else {
        write(serde_json::from_str(&ready).unwrap());
    }
    loop {
        line.clear();
        if input.read_line(&mut line).unwrap() == 0 {
            return;
        }
        let request: Value = serde_json::from_str(&line).unwrap();
        if request["operation"] == "shutdown" {
            return;
        }
        if request["operation"] == "ping" {
            if mode == "wrong-pong" {
                write(json!({"event":"pong","pid":pid,"seq":99999}));
                continue;
            }
            write(
                json!({"event":"pong","pid":pid,"seq":request["seq"],"channel":request["channel"]}),
            );
            continue;
        }
        if mode == "die" {
            return;
        }
        if mode == "bad-json" {
            println!("not-json");
            io::stdout().flush().unwrap();
            return;
        }
        if mode == "threaded" {
            let first = request.clone();
            line.clear();
            input.read_line(&mut line).unwrap();
            let second: Value = serde_json::from_str(&line).unwrap();
            write(
                json!({"event":"notice","notice":{"kind":"capability.notice"},"thread":second["thread"]}),
            );
            write(json!({"event":"result","result":second["body"],"thread":second["thread"]}));
            write(json!({"event":"result","result":first["body"],"thread":first["thread"]}));
            continue;
        }
        if mode == "mixed" {
            write(json!({"event":"pong","pid":pid,"seq":999999}));
            write(
                json!({"event":"notice","notice":{"kind":"capability.notice","text":"notice"},"thread":request["thread"]}),
            );
        }
        let value = if mode == "reverse" {
            write(
                json!({"event":"command","line":"list","thread":request["thread"],"call_id":"reverse-1"}),
            );
            line.clear();
            input.read_line(&mut line).unwrap();
            let reply: Value = serde_json::from_str(&line).unwrap();
            assert_eq!(reply["call_id"], "reverse-1");
            reply["result"].clone()
        } else {
            request["body"].clone()
        };
        write(json!({"event":"result","result":value,"thread":request["thread"]}));
    }
}
