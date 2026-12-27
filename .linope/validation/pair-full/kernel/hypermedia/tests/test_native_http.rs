use crate::{
    communication::page::{CommandOffer, model_page},
    hypermedia::{
        handle::opaque,
        http_server::ResourceServer,
        link::Link,
        link_selector,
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
    let selected = link_selector::select_links(&page, &["tools.read".into()]);
    assert_eq!(selected.followed.len(), 1);
    assert!(!selected.left.is_empty());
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
