use super::parser::*;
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
