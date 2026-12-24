//! Behaviour of the portable compiler on the shared samples.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use rosetta_engineering::{BuildOptions, Project, TRADEMARK, Vendor, build_project, object};

fn example() -> Project {
    serde_json::from_str(include_str!("../../samples/engineering/pump_status.json")).unwrap()
}

#[test]
fn emits_all_targets_and_dashboard() {
    let artifacts = build_project(&example(), &BuildOptions::default()).unwrap();
    assert!(artifacts["abb.st"].contains("FUNCTION_BLOCK PumpStatus"));
    assert!(artifacts["siemens.scl"].contains("#PressureLow := #PressureKpa < DINT#300;"));
    assert_eq!(
        artifacts["rockwell.st"],
        "// DummVinci™ Rosetta PLC | Engineering draft\nPressureLow := PressureKpa < 300;\nInspectPump := PumpRunning AND PressureLow;\n"
    );
    assert!(artifacts.values().all(|text| text.contains(TRADEMARK)));
    assert!(artifacts["hmi-bindings.csv"].contains("pump-demo,inspect_pump,InspectPump,BOOL"));
}

#[test]
fn reports_line_and_preserves_safety_gate_when_output_is_filtered() {
    let options = BuildOptions {
        targets: Some(vec![Vendor::Abb]),
        include_hmi: false,
    };
    let mut project = example();
    let result = build_project(&project, &options).unwrap();
    assert_eq!(
        result.keys().map(String::as_str).collect::<Vec<_>>(),
        vec!["abb.st", "tags.csv"]
    );

    project.body = "#InspectPump := #PressureLow;".into();
    let error = build_project(&project, &options).unwrap_err();
    assert_eq!(error.code, "read_before_assignment");
    assert_eq!(error.line, Some(1));

    let mut project = example();
    project.display.as_mut().unwrap().widgets[0].title = "GuardDoor".into();
    let error = build_project(&project, &options).unwrap_err();
    assert_eq!(error.code, "H11");
}

#[test]
fn rejects_ambiguous_or_unsafe_input() {
    for (body, expected) in [
        ("#InspectPump := VendorFnc();", "unsupported_statement"),
        ("#InspectPump := #PressureKpa;", "type_mismatch"),
        ("#PressureKpa := DINT#1;", "invalid_assignment"),
        (
            "#InspectPump := TRUE;\n#InspectPump := FALSE;",
            "invalid_assignment",
        ),
        (
            "#InspectPump := #PressureKpa < DINT#2147483648;",
            "dint_out_of_range",
        ),
        ("#PressureLow := FALSE;", "unassigned_output"),
    ] {
        let mut project = example();
        project.body = body.into();
        assert_eq!(
            build_project(&project, &BuildOptions::default())
                .unwrap_err()
                .code,
            expected
        );
    }
}

fn error_code(project: &Project) -> &'static str {
    build_project(project, &BuildOptions::default())
        .err()
        .map_or("accepted", |error| error.code)
}

#[test]
fn recognizes_embedded_safety_names() {
    for name in [
        "ESTOP1",
        "ESTOPReset",
        "M1estop",
        "WDT2",
        "LMIAlarm",
        "A2B_Switch",
        "EStopPB",
        "eStop",
        "Emergency_Stop",
        "SafetyRelay2",
        "INTERLOCKS",
        "EMERG_PB",
        "OverwindSwitch",
        "GuardDoorClosed",
        "WATCHDOGTIMER",
        "MyESTop",
    ] {
        let mut project = example();
        project.name = name.into();
        assert_eq!(error_code(&project), "H11", "{name}");
    }
    for text in [
        "E\u{2013}STOP",
        "E  STOP",
        "E/STOP",
        "SAFE\u{1c}TORQUE",
        "EMG\u{301}",
        "EM\u{1f4}",
        "ﾗｲﾄｶｰﾃﾝ",
        "E\u{17f}TOP",
        "OVERHO\u{130}ST",
        // The naming styles and languages in tests/test_gate.py.
        "EMERGENCY_STOP",
        "E_STOP",
        "EMERGENCYSTOP",
        "EmergencyStop",
        "LOAD_MOMENT",
        "GuardDoor",
        "Guard-Door",
        "watch_dog",
        "F_DI",
        "ENABLE_SWITCH",
        "ＥＭＧ stop",
        "非常停止",
        "過負荷",
        "ｲﾝﾀｰﾛｯｸ",
        "インターロック",
        "tombol darurat",
        "PENGAMAN_PINTU",
        "beban lebih motor",
    ] {
        let mut project = example();
        project.display.as_mut().unwrap().widgets[0].title = text.into();
        assert_eq!(error_code(&project), "H11", "title {text:?}");
        let mut project = example();
        project.display.as_mut().unwrap().widgets[0].unit = Some(text.into());
        assert_eq!(error_code(&project), "H11", "unit {text:?}");
    }
    for text in [
        "brake release",
        "limit switch",
        "SILO level",
        "reset",
        "conveyor run",
        "stop lamp",
    ] {
        let mut project = example();
        project.display.as_mut().unwrap().widgets[0].title = text.into();
        assert_eq!(error_code(&project), "accepted", "title {text}");
    }
    for name in ["TestOperation", "RequestOpen", "StorageLevel", "Pump2Run"] {
        let mut project = example();
        project.name = name.into();
        assert_eq!(error_code(&project), "accepted", "{name}");
    }
}

#[test]
fn requires_portable_identifiers() {
    for (name, expected) in [
        ("Tank__Level", "invalid_project"),
        ("Tank_", "invalid_project"),
        ("MAX", "reserved_identifier"),
        ("Region", "reserved_identifier"),
        ("R_TRIG", "reserved_identifier"),
        ("Tank_1_Level", "accepted"),
    ] {
        let mut project = example();
        project.name = name.into();
        assert_eq!(error_code(&project), expected, "{name}");
    }
}

#[test]
fn matches_the_reference_reader() {
    let mut project = example();
    project.body = format!("\u{1f}{}\u{1f}", project.body);
    assert_eq!(error_code(&project), "accepted");

    let sample = include_str!("../../samples/engineering/pump_status.json");
    let tag = r#"{"name": "PumpRunning", "type": "BOOL", "role": "input"}"#;
    for (from, to) in [
        (tag, r#"["PumpRunning", "BOOL", "input"]"#),
        (r#""role": "input""#, r#""role": {"input": null}"#),
        (
            r#""scope": "standard_process""#,
            r#""scope": {"standard_process": null}"#,
        ),
        (r#""source": "siemens""#, r#""source": {"siemens": null}"#),
        (r#""alarm_when": "true""#, r#""alarm_when": {"true": null}"#),
    ] {
        assert!(sample.contains(from), "{from}");
        let changed = sample.replacen(from, to, 1);
        assert!(serde_json::from_str::<Project>(&changed).is_err(), "{to}");
    }
    let start = sample.find(r#""display": "#).unwrap();
    let list = format!(
        r#"{}"display": ["pump-demo", "Main", []]}}"#,
        &sample[..start]
    );
    assert!(serde_json::from_str::<Project>(&list).is_err());
    let list = r#"[1, "standard_process", "P", "abb", [], "x", null]"#;
    let mut input = serde_json::Deserializer::from_str(list);
    assert!(object::<_, Project>(&mut input).is_err());
}
