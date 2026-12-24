//! Deterministic compiler for the Rosetta schema 1 routine subset.

mod model;
mod routine;

pub use model::{BuildError, BuildOptions, Project, Vendor, object};
use routine::{SymbolTable, parse_body};
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

/// Mark that starts every generated file and progress message.
pub const TRADEMARK: &str = "DummVinci™";
const GENERATOR: &str = "DummVinci™ Rosetta PLC";
const DRAFT_HEADER: &str = "// DummVinci™ Rosetta PLC | Engineering draft";

/// Generated files by name.
pub type Artifacts = BTreeMap<String, String>;

/// Check the complete project before emitting any selected artifact.
///
/// # Errors
///
/// Returns the first reason to refuse the project, H11 before all others.
pub fn build_project(project: &Project, options: &BuildOptions) -> Result<Artifacts, BuildError> {
    project.validate()?;
    let tags = SymbolTable::new(project)?;
    let rules = parse_body(project, &tags)?;
    let display = display_files(project, &tags)?;

    let mut artifacts = BTreeMap::new();
    for &vendor in options.vendors()? {
        artifacts.insert(
            vendor.filename().into(),
            routine::render(project, &rules, vendor)?,
        );
    }

    let mut inventory = String::from("name,type,role,generated_by\n");
    for tag in &project.tags {
        writeln!(
            inventory,
            "{},{},{},{GENERATOR}",
            tag.name, tag.kind, tag.role
        )?;
    }
    artifacts.insert("tags.csv".into(), inventory);

    if options.include_hmi
        && let Some((manifest, bindings)) = display
    {
        artifacts.insert("hmi.json".into(), manifest);
        artifacts.insert("hmi-bindings.csv".into(), bindings);
    }
    Ok(artifacts)
}

#[derive(Serialize)]
struct Manifest<'a> {
    schema_version: u8,
    controller: &'a str,
    title: &'a str,
    widgets: Vec<DisplayWidget<'a>>,
    generated_by: &'static str,
}

#[derive(Serialize)]
struct DisplayWidget<'a> {
    alias: &'a str,
    title: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    unit: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    alarm_when: Option<model::BooleanAlarm>,
}

fn display_files(
    project: &Project,
    tags: &SymbolTable<'_>,
) -> Result<Option<(String, String)>, BuildError> {
    let Some(display) = &project.display else {
        return Ok(None);
    };
    let mut bindings = String::from("controller,alias,program_tag,type,generated_by\n");
    let mut aliases = BTreeSet::new();
    let mut widgets = Vec::new();
    for widget in &display.widgets {
        let tag = tags
            .get(&widget.tag)
            .filter(|tag| tag.role != model::Role::Temp)
            .ok_or_else(|| {
                BuildError::new(
                    "invalid_hmi_tag",
                    format!("HMI requires an exposed input/output tag: {}", widget.tag),
                )
            })?;
        if !aliases.insert(widget.alias.as_str()) {
            return Err(BuildError::new(
                "duplicate_hmi_alias",
                format!("Duplicate HMI alias: {}", widget.alias),
            ));
        }
        if widget.alarm_when.is_some() && tag.kind != model::DataType::Bool {
            return Err(BuildError::new(
                "invalid_hmi_alarm",
                format!("Boolean alarm requires BOOL: {}", tag.name),
            ));
        }
        widgets.push(DisplayWidget {
            alias: &widget.alias,
            title: widget.title.trim(),
            unit: widget.unit.as_deref().map(str::trim),
            alarm_when: widget.alarm_when,
        });
        writeln!(
            bindings,
            "{},{},{},{},{GENERATOR}",
            display.controller, widget.alias, tag.name, tag.kind
        )?;
    }
    let manifest = Manifest {
        schema_version: 1,
        controller: &display.controller,
        title: display.title.trim(),
        widgets,
        generated_by: GENERATOR,
    };
    let json = serde_json::to_string_pretty(&manifest)?;
    Ok(Some((format!("{json}\n"), bindings)))
}
