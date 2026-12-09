use regex::Regex;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use std::{fmt, sync::LazyLock};

static IDENTIFIER: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\A[A-Za-z][A-Za-z0-9_]{0,31}\z").unwrap());
static ALIAS: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\z").unwrap());

#[derive(
    Clone, Copy, Debug, Deserialize, Eq, Ord, PartialEq, PartialOrd, JsonSchema, clap::ValueEnum,
)]
#[serde(rename_all = "lowercase")]
pub enum Vendor {
    Abb,
    Siemens,
    Rockwell,
}

impl Vendor {
    pub const ALL: [Self; 3] = [Self::Abb, Self::Siemens, Self::Rockwell];

    pub fn filename(self) -> &'static str {
        match self {
            Self::Abb => "abb.st",
            Self::Siemens => "siemens.scl",
            Self::Rockwell => "rockwell.st",
        }
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, JsonSchema)]
#[serde(rename_all = "UPPERCASE")]
pub enum DataType {
    Bool,
    Dint,
}

impl fmt::Display for DataType {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Bool => "BOOL",
            Self::Dint => "DINT",
        })
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, JsonSchema)]
#[serde(rename_all = "lowercase")]
pub enum Role {
    Input,
    Output,
    Temp,
}

impl fmt::Display for Role {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Input => "input",
            Self::Output => "output",
            Self::Temp => "temp",
        })
    }
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Tag {
    #[schemars(regex(pattern = "^[A-Za-z][A-Za-z0-9_]{0,31}$"))]
    pub name: String,
    #[serde(rename = "type")]
    pub kind: DataType,
    pub role: Role,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, JsonSchema)]
#[serde(rename_all = "lowercase")]
pub enum BooleanAlarm {
    True,
    False,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Widget {
    #[schemars(regex(pattern = "^[A-Za-z][A-Za-z0-9_]{0,31}$"))]
    pub tag: String,
    #[schemars(regex(pattern = "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"))]
    pub alias: String,
    #[schemars(length(min = 1, max = 100))]
    pub title: String,
    #[schemars(length(min = 1, max = 100))]
    pub unit: Option<String>,
    pub alarm_when: Option<BooleanAlarm>,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Display {
    #[schemars(regex(pattern = "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"))]
    pub controller: String,
    #[schemars(length(min = 1, max = 100))]
    pub title: String,
    #[schemars(length(min = 1, max = 32))]
    pub widgets: Vec<Widget>,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Scope {
    StandardProcess,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Project {
    #[schemars(range(min = 1, max = 1))]
    pub schema_version: u8,
    #[serde(rename = "scope")]
    pub _scope: Scope,
    #[schemars(regex(pattern = "^[A-Za-z][A-Za-z0-9_]{0,31}$"))]
    pub name: String,
    pub source: Vendor,
    #[schemars(length(min = 2, max = 256))]
    pub tags: Vec<Tag>,
    #[schemars(length(min = 1, max = 32768))]
    pub body: String,
    pub display: Option<Display>,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields, default)]
pub struct BuildOptions {
    /// Omit targets to produce files for all three vendors.
    #[schemars(length(min = 1, max = 3))]
    pub targets: Option<Vec<Vendor>>,
    /// Include the optional HMI manifest and binding inventory.
    pub include_hmi: bool,
}

impl Default for BuildOptions {
    fn default() -> Self {
        Self {
            targets: None,
            include_hmi: true,
        }
    }
}

impl BuildOptions {
    pub(crate) fn vendors(&self) -> Result<&[Vendor], BuildError> {
        let vendors = self.targets.as_deref().unwrap_or(&Vendor::ALL);
        if vendors.is_empty()
            || vendors.len() > Vendor::ALL.len()
            || vendors
                .iter()
                .enumerate()
                .any(|(i, item)| vendors[..i].contains(item))
        {
            return Err(BuildError::new(
                "invalid_targets",
                "Select one to three distinct targets.",
            ));
        }
        Ok(vendors)
    }
}

fn require(condition: bool, message: &'static str) -> Result<(), BuildError> {
    if condition {
        Ok(())
    } else {
        Err(BuildError::new("invalid_project", message))
    }
}

fn valid_label(text: &str) -> bool {
    (1..=100).contains(&text.trim().chars().count())
}

impl Project {
    pub(crate) fn validate(&self) -> Result<(), BuildError> {
        require(self.schema_version == 1, "schema_version must be 1.")?;
        require(IDENTIFIER.is_match(&self.name), "Invalid project name.")?;
        require(
            (2..=256).contains(&self.tags.len()),
            "A project must declare 2 to 256 tags.",
        )?;
        require(
            (1..=32_768).contains(&self.body.chars().count()),
            "Body must contain 1 to 32768 characters.",
        )?;
        for tag in &self.tags {
            require(IDENTIFIER.is_match(&tag.name), "Invalid tag name.")?;
        }
        if let Some(display) = &self.display {
            require(
                ALIAS.is_match(&display.controller),
                "Invalid HMI controller alias.",
            )?;
            require(valid_label(&display.title), "Invalid HMI title.")?;
            require(
                (1..=32).contains(&display.widgets.len()),
                "HMI requires 1 to 32 widgets.",
            )?;
            for widget in &display.widgets {
                require(IDENTIFIER.is_match(&widget.tag), "Invalid HMI tag name.")?;
                require(ALIAS.is_match(&widget.alias), "Invalid HMI tag alias.")?;
                require(valid_label(&widget.title), "Invalid HMI widget title.")?;
                require(
                    widget.unit.as_deref().is_none_or(valid_label),
                    "Invalid HMI widget unit.",
                )?;
            }
        }
        Ok(())
    }
}

#[derive(Debug, Serialize)]
pub struct BuildError {
    pub code: &'static str,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub line: Option<usize>,
}

impl BuildError {
    pub(crate) fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
            line: None,
        }
    }

    pub(crate) fn at(mut self, line: usize) -> Self {
        self.line = Some(line);
        self
    }
}

impl fmt::Display for BuildError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if let Some(line) = self.line {
            write!(f, "Line {line}: ")?;
        }
        f.write_str(&self.message)
    }
}

impl std::error::Error for BuildError {}
