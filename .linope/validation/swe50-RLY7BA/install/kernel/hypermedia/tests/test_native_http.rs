use crate::{
    communication::page::{CommandOffer, model_page},
    hypermedia::{
        handle::opaque,
        http_server::ResourceServer,
        link::Link,
        memory_page::{memory_page, page_document},
        representation_json::links_for_state,
        uri,
    },
    test_support::Temp,
};
use serde_json::{Value, json};
use std::{
    io::{Read, Write},
    net::TcpStream,
    sync::atomic::Ordering,
};

#[test]
fn state_menus_and_opaque_uri_roundtrips_match_the_reference() {
    for (state, expected) in [
        ("resident", vec!["self", "content", "pin", "swap"]),
        ("pinned", vec!["self", "content"]),
        ("swapped", vec!["self", "admit"]),
    ] {
        let links = links_for_state("private.txt", &"a".repeat(32), state);
        assert_eq!(
            links
                .iter()
                .map(|link| link.relation.as_str())
                .collect::<Vec<_>>(),
            expected
        );
    }
    let link = Link::new("pin", "C:/private/中文.txt", &opaque(&["secret", "1"]));
    let href = uri::resource_uri(&link, "http://127.0.0.1:1234").unwrap();
    assert!(!href.contains("private"));
    assert_eq!(uri::parse_resource_uri(&href).unwrap(), link.handle);
    assert_eq!(
        uri::parse_action_uri(&uri::action_uri(&link, "http://localhost:1").unwrap()).unwrap(),
        (link.handle.clone(), "pin".into())
    );
    assert_ne!(opaque(&["secret", "1"]), opaque(&["secret", "2"]));
    for bad in [
        "https://remote.test/resources/aa",
        "file:///resources/aa",
        "http://localhost/resources/zz",
        "http://localhost/resources/aa?x=1",
        "http://localhost/resources/aa#fragment",
        "http://localhost/not-resources/aa",
    ] {
        assert!(uri::parse_resource_uri(bad).is_err(), "{bad}");
    }
}

#[test]
fn memory_pages_select_rows_and_expose_commands_without_executing_them() {
    let rows = vec![
        json!({"address":"message/0","kind":"user","content":"old","seq":1}),
        json!({"address":"task/0","kind":"other","content":"new","state":"resulted","time":"t","seq":2}),
    ];
    let offer = CommandOffer {
        way: "tool".into(),
        capability: "tools.read".into(),
        pid: 7,
        schema: json!({"required":["file"]}),
    };
    let page = model_page(&rows, "scope", 2, &[offer], Some(&rows[1..]), None);
    let document = page_document(&page);
    assert_eq!(document["rows"].as_array().unwrap().len(), 1);
    assert_eq!(document["state"], "resulted");
    assert_eq!(
        document["_links"]["tool:tools.read"]["method"],
        "resource.operate"
    );
    assert_eq!(
        document["_links"]["tool:tools.read"]["pointer"],
        "tools.read"
    );
    assert!(
        !document["_links"]["tool:tools.read"]["handle"]
            .as_str()
            .unwrap()
            .is_empty()
    );
    assert_eq!(document["_links"]["tool:tools.read"]["pid"], 7);
    assert!(document["_links"].get("message/0").is_none());
    assert!(document["_links"]["answer"].get("time").is_none());
    let plain = page_document(&memory_page(&rows, 2, None, None));
    assert_eq!(plain["_links"], json!({}));
    let link =
        crate::hypermedia::memory_page::read_link(6, "message/3", 4, "message/3", 1, "hello");
    assert_eq!(link["tool"], "process_show");
    assert_eq!(link["pid"], 6);
    assert_eq!(link["selector"], "message/3");
    assert_eq!(link["version"], 4);
}

#[test]
fn preview_and_read_offsets_use_unicode_characters() {
    use crate::command::process::show::Show;
    use crate::hypermedia::memory_page::{fragment, read_link};
    for ch in ["a", "中", "🚀", "fn f() { let s = \"a\"; }"] {
        for size in [39999, 40000, 40001, 199999, 200000, 200001] {
            let text: String = ch.chars().cycle().take(size).collect();
            let link = read_link(6, "message/3", 4, "message/3", 1, &text);
            assert_eq!(
                link["preview"],
                text.chars().take(40000).collect::<String>()
            );
            let mut show = Show::default();
            let first = fragment(&text, &show).unwrap();
            if size <= 200000 {
                assert_eq!(first, text);
            } else {
                let part: serde_json::Value = serde_json::from_str(&first).unwrap();
                assert_eq!(part["next_offset"], 200000);
                show.offset = part["next_offset"].as_u64().unwrap() as usize;
                assert_eq!(
                    format!(
                        "{}{}",
                        part["content"].as_str().unwrap(),
                        fragment(&text, &show).unwrap()
                    ),
                    text
                );
            }
        }
    }
}

fn request(port: u16, method: &str, target: &str, json: bool) -> (u16, Vec<u8>) {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    stream
        .set_read_timeout(Some(std::time::Duration::from_secs(5)))
        .unwrap();
    write!(stream,"{method} {target} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nContent-Length: 0\r\nAccept: {}\r\n\r\n",if json{"application/json"}else{"text/plain"}).unwrap();
    let mut bytes = Vec::new();
    stream.read_to_end(&mut bytes).unwrap();
    let split = bytes.windows(4).position(|b| b == b"\r\n\r\n").unwrap();
    let head = std::str::from_utf8(&bytes[..split]).unwrap();
    (
        head.split_whitespace().nth(1).unwrap().parse().unwrap(),
        bytes[split + 4..].to_vec(),
    )
}

#[test]
fn real_loopback_http_preserves_ledger_fields_and_cleans_the_server_marker() {
    let temp = Temp::new();
    let body = temp.0.join("note.txt");
    std::fs::write(&body, "正文 中文").unwrap();
    std::fs::write(temp.0.join("note.txt.summary"), "summary").unwrap();
    let ledger = temp.0.join("resources.json");
    crate::resource::memory::backends::replace_json(&ledger,&json!({"unknown":42,"sections":{"other":{"x":1},"resource":{"pages":{"key":{"page":{"address":body,"size":10,"state":"resident","custom":"kept"},"link":{"relation":"self","resource_id":body,"handle":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}}}}}})).unwrap();
    let server = ResourceServer::bind(&temp.0, "file:resources.json", "127.0.0.1", 0).unwrap();
    let port = server.port;
    assert_ne!(port, 0);
    assert!(ResourceServer::bind(&temp.0, "file:resources.json", "127.0.0.1", 0).is_err());
    assert!(ResourceServer::bind(&temp.0, "file:other.json", "0.0.0.0", 0).is_err());
    assert!(ResourceServer::bind(&temp.0, "memory:test", "127.0.0.1", 0).is_err());
    let stopping = server.stopping.clone();
    let worker = std::thread::spawn(move || server.serve().unwrap());
    let path = "/resources/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    assert_eq!(request(port, "GET", path, true).0, 200);
    assert_eq!(
        request(port, "GET", &(path.to_owned() + "/content"), false),
        (200, "正文 中文".as_bytes().to_vec())
    );
    assert_eq!(
        request(port, "POST", &(path.to_owned() + "/swap"), true).0,
        200
    );
    assert_eq!(
        request(port, "GET", &(path.to_owned() + "/content"), true).0,
        409
    );
    assert_eq!(
        request(port, "POST", &(path.to_owned() + "/admit"), true).0,
        200
    );
    assert_eq!(
        request(port, "POST", &(path.to_owned() + "/pin"), true).0,
        200
    );
    let content = request(port, "GET", &(path.to_owned() + "/content"), true);
    let payload: Value = serde_json::from_slice(&content.1).unwrap();
    assert_eq!(payload["content"], "summary");
    assert_eq!(
        request(port, "POST", &(path.to_owned() + "/pin"), true).0,
        409
    );
    assert_eq!(
        request(port, "POST", &(path.to_owned() + "/swap"), true).0,
        409
    );
    assert_eq!(request(port, "GET", "/resources/bb", true).0, 404);
    assert_eq!(
        request(port, "GET", &(path.to_owned() + "?x=1"), true).0,
        400
    );
    assert_eq!(request(port, "GET", "/invalid", true).0, 400);
    let saved = crate::resource::memory::backends::read_json(&ledger).unwrap();
    assert_eq!(saved["unknown"], 42);
    assert_eq!(
        saved["sections"]["resource"]["pages"]["key"]["page"]["custom"],
        "kept"
    );
    stopping.store(true, Ordering::Relaxed);
    worker.join().unwrap();
    assert!(!temp.0.join("http-server.json").exists());
}

#[test]
fn invalid_ledger_rows_are_ignored_and_missing_body_reports_404() {
    let temp = Temp::new();
    let path = temp.0.join("resources.json");
    crate::resource::memory::backends::replace_json(&path,&json!({"sections":{"resource":{"pages":{"bad":{"page":{"address":"x","size":-1,"state":"resident"},"link":{"relation":"self","resource_id":"x","handle":"aa"}},"ok":{"page":{"address":temp.0.join("missing"),"size":0,"state":"resident"},"link":{"relation":"self","resource_id":"x","handle":"bb"}}}}}})).unwrap();
    let server = ResourceServer::bind(&temp.0, "file:resources.json", "127.0.0.1", 0).unwrap();
    assert_eq!(
        server.respond("GET", "/resources/aa", true, "").unwrap().0,
        404
    );
    assert_eq!(
        server
            .respond("GET", "/resources/bb/content", false, "")
            .unwrap()
            .0,
        404
    );
}

#[test]
fn process_page_requires_current_session_and_live_handle() {
    use crate::{file_system::message::FileMessage, runtime::KernelRuntime};
    let temp = Temp::new();
    let mut k = KernelRuntime::open(temp.0.clone(), temp.0.clone()).unwrap();
    let path = temp.0.join("owned.txt");
    std::fs::write(&path, "owned").unwrap();
    let launch=k.launch_record(&json!({"capability":"reader","authority":"admin","resources":[{"kind":"file","alias":"workspace","identity":{"root":temp.0},"operations":["read"]}]})).unwrap();
    let who = k
        .hello(&FileMessage::request(
            json!(1),
            "hello",
            json!({"protocol":2,"role":"capability","credential":launch["credential"]}),
        ))
        .unwrap();
    let grant = k.pool.grants_for(who.pid).unwrap()[0].clone();
    let row = json!({"instance_id":who.instance_id,"page":{"address":path,"state":"resident"},"link":{"relation":"self","resource_id":grant.resource_id,"handle":grant.handle}});
    crate::resource::memory::backends::replace_json(
        &temp.0.join("pages.json"),
        &json!({"sections":{"resource":{"pages":{"owned":row}}}}),
    )
    .unwrap();
    let mut server = ResourceServer::bind(&temp.0, "file:pages.json", "127.0.0.1", 0).unwrap();
    k.link_server(&mut server);
    let url = format!("/resources/{}/content", grant.handle);
    let code = |session: &str| server.respond("GET", &url, false, session).unwrap().0;
    assert_eq!(code(""), 401);
    assert_eq!(code(&who.connection_id), 200);
    k.pool.revoke(&grant.handle).unwrap();
    k.book.drop_handle(who.pid, &grant.handle).unwrap();
    k.refresh_resource_access();
    assert_eq!(code(&who.connection_id), 403);
    k.sessions.close_session(&who.connection_id);
    k.refresh_resource_access();
    assert_eq!(code(&who.connection_id), 401);
}

#[test]
fn context_fragments_check_the_whole_range_before_paginating() {
    use crate::command::process::show::parse;
    use crate::hypermedia::memory_page::fragment;
    let show = |args: &str| {
        let words = crate::command::grammar::parser::tokenize(args).unwrap();
        parse("6", &words)
    };
    let long = "x".repeat(9000);
    assert!(fragment(&long, &show("message/0 --start 1 --end 2").unwrap()).is_err());
    assert!(show("message/0 --start 0 --end 1").is_err());
    assert!(show("message/0 --start 1").is_err());
    assert!(fragment(&long, &show("message/0 --offset 9100").unwrap()).is_err());
    assert_eq!(
        fragment("a\nb\nc", &show("message/0 --start 2 --end 2").unwrap()).unwrap(),
        "b"
    );
}
