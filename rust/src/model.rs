use regex::Regex;
use schemars::JsonSchema;
use serde::{
    Deserialize, Deserializer, Serialize,
    de::{IntoDeserializer, MapAccess, Visitor, value::MapAccessDeserializer},
};
use std::{fmt, marker::PhantomData, sync::LazyLock};

#[expect(clippy::expect_used, reason = "constant input, covered by tests")]
static IDENTIFIER: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\A[A-Za-z](?:_?[A-Za-z0-9])*\z").expect("valid pattern"));
#[expect(clippy::expect_used, reason = "constant input, covered by tests")]
static ALIAS: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\z").expect("valid pattern"));

/// Reads a struct from a JSON object. The derived reader also accepts an array of field values.
struct Object<T>(T);

impl<'de, T: Deserialize<'de>> Deserialize<'de> for Object<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct ObjectVisitor<T>(PhantomData<T>);

        impl<'de, T: Deserialize<'de>> Visitor<'de> for ObjectVisitor<T> {
            type Value = Object<T>;

            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("an object")
            }

            fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<Self::Value, A::Error> {
                T::deserialize(MapAccessDeserializer::new(map)).map(Object)
            }
        }

        deserializer.deserialize_map(ObjectVisitor(PhantomData))
    }
}

/// Read one struct strictly. Use this for the top-level project.
///
/// # Errors
///
/// Returns the deserializer's error if the input is not one JSON object with
/// exactly the expected fields.
pub fn object<'de, D: Deserializer<'de>, T: Deserialize<'de>>(
    deserializer: D,
) -> Result<T, D::Error> {
    Object::deserialize(deserializer).map(|item| item.0)
}

fn objects<'de, D: Deserializer<'de>, T: Deserialize<'de>>(
    deserializer: D,
) -> Result<Vec<T>, D::Error> {
    let items = Vec::<Object<T>>::deserialize(deserializer)?;
    Ok(items.into_iter().map(|item| item.0).collect())
}

fn optional_object<'de, D: Deserializer<'de>, T: Deserialize<'de>>(
    deserializer: D,
) -> Result<Option<T>, D::Error> {
    Ok(Option::<Object<T>>::deserialize(deserializer)?.map(|item| item.0))
}

/// Reads an enum from a JSON string. The derived reader also accepts `{"name": null}`.
fn token<'de, D: Deserializer<'de>, T: Deserialize<'de>>(deserializer: D) -> Result<T, D::Error> {
    T::deserialize(String::deserialize(deserializer)?.into_deserializer())
}

fn optional_token<'de, D: Deserializer<'de>, T: Deserialize<'de>>(
    deserializer: D,
) -> Result<Option<T>, D::Error> {
    Option::<String>::deserialize(deserializer)?
        .map(|text| T::deserialize(text.into_deserializer()))
        .transpose()
}

#[derive(
    Clone, Copy, Debug, Deserialize, Eq, Ord, PartialEq, PartialOrd, JsonSchema, clap::ValueEnum,
)]
#[serde(rename_all = "lowercase")]
#[expect(
    missing_docs,
    reason = "variant docs would split the enum in the tool schema"
)]
pub enum Vendor {
    Abb,
    Siemens,
    Rockwell,
}

impl Vendor {
    /// Every vendor, in output order.
    pub const ALL: [Self; 3] = [Self::Abb, Self::Siemens, Self::Rockwell];

    /// Name of the generated source file.
    #[must_use]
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
    #[schemars(length(max = 32), regex(pattern = "^[A-Za-z](?:_?[A-Za-z0-9])*$"))]
    pub name: String,
    #[serde(rename = "type", deserialize_with = "token")]
    pub kind: DataType,
    #[serde(deserialize_with = "token")]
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
    #[schemars(length(max = 32), regex(pattern = "^[A-Za-z](?:_?[A-Za-z0-9])*$"))]
    pub tag: String,
    #[schemars(regex(pattern = "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"))]
    pub alias: String,
    #[schemars(length(min = 1, max = 100))]
    pub title: String,
    #[schemars(length(min = 1, max = 100))]
    pub unit: Option<String>,
    #[serde(default, deserialize_with = "optional_token")]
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
    #[serde(deserialize_with = "objects")]
    pub widgets: Vec<Widget>,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Scope {
    StandardProcess,
}

/// One schema 1 project: tags, a routine body, and an optional HMI page.
#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Project {
    /// Always 1.
    #[schemars(range(min = 1, max = 1))]
    pub schema_version: u8,
    #[serde(rename = "scope", deserialize_with = "token")]
    _scope: Scope,
    /// Block name in the generated sources.
    #[schemars(length(max = 32), regex(pattern = "^[A-Za-z](?:_?[A-Za-z0-9])*$"))]
    pub name: String,
    /// Vendor dialect the body is written in.
    #[serde(deserialize_with = "token")]
    pub source: Vendor,
    /// 2 to 256 declared tags, at least one of them an output.
    #[schemars(length(min = 2, max = 256))]
    #[serde(deserialize_with = "objects")]
    pub tags: Vec<Tag>,
    /// One assignment per line.
    #[schemars(length(min = 1, max = 32768))]
    pub body: String,
    /// Optional HMI page bound to declared tags.
    #[serde(default, deserialize_with = "optional_object")]
    pub display: Option<Display>,
}

/// What to generate.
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

fn valid_identifier(text: &str) -> bool {
    text.len() <= 32 && IDENTIFIER.is_match(text)
}

fn valid_label(text: &str) -> bool {
    (1..=100).contains(&text.trim().chars().count())
}

impl Project {
    pub(crate) fn validate(&self) -> Result<(), BuildError> {
        require(self.schema_version == 1, "schema_version must be 1.")?;
        require(valid_identifier(&self.name), "Invalid project name.")?;
        require(
            (2..=256).contains(&self.tags.len()),
            "A project must declare 2 to 256 tags.",
        )?;
        require(
            (1..=32_768).contains(&self.body.chars().count()),
            "Body must contain 1 to 32768 characters.",
        )?;
        for tag in &self.tags {
            require(valid_identifier(&tag.name), "Invalid tag name.")?;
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
                require(valid_identifier(&widget.tag), "Invalid HMI tag name.")?;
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

/// Why a project was refused. No artifact is returned with it.
#[derive(Debug, Serialize)]
pub struct BuildError {
    /// Stable code for programs, for example `H11`.
    pub code: &'static str,
    /// Text for people.
    pub message: String,
    /// Line in the routine body, counted from 1.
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

impl From<fmt::Error> for BuildError {
    fn from(error: fmt::Error) -> Self {
        Self::new("internal_error", error.to_string())
    }
}

impl From<serde_json::Error> for BuildError {
    fn from(error: serde_json::Error) -> Self {
        Self::new("internal_error", error.to_string())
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
