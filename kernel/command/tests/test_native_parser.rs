use super::grammar::parser::*;
use serde_json::json;
fn words(text: &str) -> Vec<String> {
    tokenize(text).unwrap()
}
#[test]
fn quotes_body_repeat_flags_and_global_environment_keep_their_values() {
    assert_eq!(
        words("create 'space name.txt' -- 'KEY=a b'"),
        vec!["create", "space name.txt", "--", "KEY=a b"]
    );
    let argv = split_line("model run -- {\"question\":\"a -- b\"}").unwrap();
    assert_eq!(argv[3], "{\"question\":\"a -- b\"}");
    let invocation=parse(&words("thing --change model=x --change context_limit=4096 --count=2 --ping --env-file secrets.env --env A_KEY --env B_KEY --json -- text"),&[("change","repeat"),("count","int"),("ping","bool")]).unwrap();
    assert_eq!(invocation.options["count"], 2);
    assert_eq!(invocation.options["ping"], true);
    assert_eq!(
        changes(invocation.options.get("change")).unwrap(),
        vec![
            ("model".into(), "x".into()),
            ("context_limit".into(), "4096".into())
        ]
    );
    assert_eq!(invocation.env_keys, vec!["A_KEY", "B_KEY"]);
    assert_eq!(invocation.body.as_deref(), Some("text"));
    assert!(invocation.as_json);
    for text in [
        "x --missing",
        "--count",
        "--ping=value",
        "--count nope",
        "--env KEY=value --env-file secrets.env",
        "--env KEY",
    ] {
        assert!(
            parse(&words(text), &[("count", "int"), ("ping", "bool")]).is_err(),
            "{text}"
        );
    }
    assert!(tokenize("'unclosed").is_err());
    assert_eq!(body_value("{\"a\":1}"), json!({"a":1}));
    assert_eq!(body_value("{broken}"), json!("{broken}"));
    let special = "apostrophe ' and 中文 \\";
    assert_eq!(tokenize(&quote(special)).unwrap(), vec![special]);
}
#[test]
fn duration_aliases_and_invalid_markers_are_checked() {
    use super::process::listen::duration_seconds;
    for (raw, seconds) in [
        ("1s", 1),
        ("2MIN", 120),
        (" 3hours ", 10800),
        ("1week", 604800),
    ] {
        assert_eq!(duration_seconds(raw).unwrap(), seconds);
    }
    for raw in ["0s", "-1m", "3", "seconds", "1.5h", "9999999999999999999w"] {
        assert!(duration_seconds(raw).is_err());
    }
}

#[test]
fn commands_accept_one_wire_format_at_a_time() {
    use super::grammar::dispatch::parse;
    let line = parse(&json!({"text":"linope load tool 73 with model -- 你好 -- world"})).unwrap();
    assert_eq!(
        line,
        parse(&json!({"argv":["load","tool","73","with","model","--","你好 -- world"]})).unwrap()
    );
    assert!(parse(&json!({"text":"list","argv":["help"]})).is_err());
}

#[test]
fn prompt_file_grammar_does_not_fall_through_to_inference() {
    use super::process::listen::{Payload, parse_load};
    let load = parse_load(
        "tool",
        "3",
        &["for", "2h", "--", "1 \"folder with spaces/file.md\" !"],
    )
    .unwrap();
    let Payload::Prompt(file) = load.payload else {
        panic!()
    };
    assert_eq!(file.place, Some(1));
    assert_eq!(file.seconds, Some(7200));
    assert_eq!(file.path, "folder with spaces/file.md");
    assert!(file.replace);
    for value in [
        "for 0s",
        "for 30",
        "forever extra",
        "for",
        "times 2",
        "once",
        "with model for 2q",
    ] {
        let mut parts: Vec<_> = value.split_whitespace().collect();
        parts.extend(["--", "test.md"]);
        assert!(parse_load("tool", "3", &parts).is_err());
    }
    assert!(parse_load("tool", "3", &["fe", "--", "0 a.md"]).is_err());
    assert!(parse_load("tool", "3", &["fe", "--", ""]).is_err());
}

#[test]
fn inference_flag_and_history_are_independent() {
    use super::process::listen::{Payload, parse_load};
    for (args, flag, scope) in [
        (vec![], false, ""),
        (vec!["no", "model"], false, ""),
        (vec!["with", "model"], true, ""),
        (vec!["with", "model", "chat/message"], true, "chat/message"),
    ] {
        let mut argv = args;
        argv.extend(["--", r#"{"file_path":"a -- b"}"#]);
        let Payload::Message {
            with_model,
            selector,
            body,
            ..
        } = parse_load("tool", "8", &argv).unwrap().payload
        else {
            panic!()
        };
        assert_eq!((with_model, selector.as_str()), (flag, scope));
        assert_eq!(body["file_path"], "a -- b");
    }
}
