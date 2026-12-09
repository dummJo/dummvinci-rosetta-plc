use rosetta_engineering::{BuildOptions, Project, TRADEMARK, Vendor, build_project};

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
