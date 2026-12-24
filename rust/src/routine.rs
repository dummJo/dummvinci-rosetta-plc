use crate::model::{DataType, Role, Tag};
use crate::{BuildError, DRAFT_HEADER, Project, Vendor};
use regex::{Captures, Regex, RegexBuilder, RegexSet};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::{self, Write};
use std::sync::LazyLock;
use unicode_normalization::UnicodeNormalization;

// Keep in step with RESERVED in src/plc_mcp/engineering.py. The parity check proves that Rust refuses every word in it.
const RESERVED: &str = "
    AND OR XOR NOT MOD TRUE FALSE IF THEN ELSE ELSIF END_IF CASE OF END_CASE
    FOR TO BY DO END_FOR WHILE END_WHILE REPEAT UNTIL END_REPEAT RETURN EXIT
    EN ENO BEGIN END PROGRAM END_PROGRAM FUNCTION END_FUNCTION FUNCTION_BLOCK
    END_FUNCTION_BLOCK VAR VAR_INPUT VAR_OUTPUT VAR_IN_OUT VAR_TEMP VAR_GLOBAL
    VAR_EXTERNAL END_VAR RETAIN NON_RETAIN CONSTANT ARRAY STRUCT END_STRUCT TYPE
    END_TYPE BOOL BYTE WORD DWORD LWORD INT DINT LINT UINT UDINT ULINT SINT USINT
    REAL LREAL TIME LTIME DATE STRING WSTRING TON TOF CTU CTD CTUD
    ABS ACOS ACTION ADD ADR ADRINST ANDN AND_THEN ANY ASIN AT ATAN BITADR BLOCK_DB
    BLOCK_FB BLOCK_FC BLOCK_SDB BLOCK_SFB BLOCK_SFC CAL CALC CALCN CHAR CONST
    CONTINUE COS COUNTER DATA_BLOCK DATE_AND_TIME DIV DT ELSEIF END_ACTION
    END_CONST END_DATA_BLOCK END_LABEL END_ORGANIZATION_BLOCK END_REGION EQ EXP
    EXPT F_TRIG GE GOTO GT INDEXOF INI JMP JMPC JMPCN LABEL LD LDN LE LN LOG LT
    MAX METHOD MIN MOVE MUL MUX NE NIL OK ORGANIZATION_BLOCK ORN OR_ELSE PARAMS
    PERSISTENT POINTER R READ_ONLY READ_WRITE REFERENCE REGION RET RETC RETCN ROL
    ROR RS R_TRIG S S5TIME SEL SHL SHR SIN SIZEOF SQRT SR ST STN SUB SUPER TAN
    THIS TIMER TIME_OF_DAY TOD TP TRUNC VAR_ACCESS VAR_CONFIG VAR_CONSTANT
    VAR_STAT VOID XORN
";
const ATOM: &str = r"(?:DINT#-?[0-9]+|-?[0-9]+|#?[A-Za-z][A-Za-z0-9_]*)";
#[expect(clippy::expect_used, reason = "constant input, covered by tests")]
static STATEMENT: LazyLock<Regex> = LazyLock::new(|| {
    RegexBuilder::new(&format!(
        r"\A(?P<target>#?[A-Za-z][A-Za-z0-9_]*)\s*:=\s*(?:(?P<unary>NOT)\s+)?(?P<left>{ATOM})(?:\s*(?P<binary>\b(?:AND|OR|XOR)\b|<>|<=|>=|=|<|>)\s*(?P<right>{ATOM}))?\s*;\z"
    ))
    .unicode(false)
    .case_insensitive(true)
    .build()
    .expect("valid pattern")
});

#[expect(clippy::expect_used, reason = "constant input, covered by tests")]
static SAFETY: LazyLock<RegexSet> = LazyLock::new(|| {
    let data = include_str!("../../src/plc_mcp/analysis/safety_patterns.json");
    let patterns: Vec<(String, String)> =
        serde_json::from_str(data).expect("valid safety patterns");
    RegexSet::new(
        patterns
            .into_iter()
            .map(|(pattern, _)| format!("(?i){pattern}")),
    )
    .expect("valid safety regexes")
});

pub(crate) struct SymbolTable<'a>(BTreeMap<String, &'a Tag>);

impl<'a> SymbolTable<'a> {
    pub(crate) fn new(project: &'a Project) -> Result<Self, BuildError> {
        let names = std::iter::once(project.name.as_str())
            .chain(project.tags.iter().map(|tag| tag.name.as_str()));
        let labels = project.display.iter().flat_map(|display| {
            [display.title.as_str(), display.controller.as_str()]
                .into_iter()
                .chain(display.widgets.iter().flat_map(|widget| {
                    [
                        widget.title.as_str(),
                        widget.alias.as_str(),
                        widget.unit.as_deref().unwrap_or_default(),
                    ]
                }))
        });
        if names.clone().chain(labels).any(has_safety_marker) {
            return Err(BuildError::new(
                "H11",
                "H11: safety-related scope requires the certified engineering workflow.",
            ));
        }
        for name in names {
            if RESERVED
                .split_ascii_whitespace()
                .any(|reserved| reserved.eq_ignore_ascii_case(name))
            {
                return Err(BuildError::new(
                    "reserved_identifier",
                    format!("Reserved identifier: {name}"),
                ));
            }
        }
        let mut tags = BTreeMap::new();
        for tag in &project.tags {
            let key = tag.name.to_ascii_lowercase();
            if tag.name.eq_ignore_ascii_case(&project.name) || tags.insert(key, tag).is_some() {
                return Err(BuildError::new(
                    "conflicting_identifier",
                    format!("Conflicting identifier: {}", tag.name),
                ));
            }
        }
        if !project.tags.iter().any(|tag| tag.role == Role::Output) {
            return Err(BuildError::new(
                "missing_output",
                "At least one output is required.",
            ));
        }
        Ok(Self(tags))
    }

    pub(crate) fn get(&self, name: &str) -> Option<&'a Tag> {
        self.0.get(&name.to_ascii_lowercase()).copied()
    }

    fn resolve_symbol(&self, text: &str, source: Vendor) -> Result<&'a Tag, BuildError> {
        if text.starts_with('#') != (source == Vendor::Siemens) {
            return Err(BuildError::new(
                "invalid_symbol_prefix",
                "Siemens symbols require #; ABB and Logix symbols use plain names.",
            ));
        }
        self.get(text.trim_start_matches('#'))
            .ok_or_else(|| BuildError::new("undeclared_tag", format!("Undeclared tag: {text}")))
    }
}

/// Match the text, its NFKC form for full-width and half-width input, and ASCII word forms.
/// Keep the unsplit form for names such as A2B.
fn has_safety_marker(text: &str) -> bool {
    let folded: String = text.nfkc().collect();
    // Decompose accents so that they end a word instead of hiding its last letter.
    let ascii: String = text
        .replace(['\u{0130}', '\u{0131}'], "i")
        .nfkd()
        .map(|ch| if ch.is_ascii_alphanumeric() { ch } else { ' ' })
        .collect();
    let words = ascii.split_ascii_whitespace().collect::<Vec<_>>().join(" ");
    [
        split_words(&words, false),
        split_words(&words, true),
        words,
        folded,
        text.to_owned(),
    ]
    .iter()
    .any(|form| SAFETY.is_match(form))
}

/// Separate digits and capitalized words. Acronym mode also turns `ESTOPReset` into `ESTOP Reset`.
fn split_words(words: &str, acronyms: bool) -> String {
    let bytes = words.as_bytes();
    let mut result = String::with_capacity(words.len() * 2);
    for (index, ch) in words.char_indices() {
        if let Some(previous) = index.checked_sub(1).map(|i| bytes[i])
            && ((previous.is_ascii_lowercase() && ch.is_ascii_uppercase())
                || (previous.is_ascii_alphabetic() && ch.is_ascii_digit())
                || (previous.is_ascii_digit() && ch.is_ascii_alphabetic())
                || (acronyms
                    && previous.is_ascii_uppercase()
                    && ch.is_ascii_uppercase()
                    && bytes.get(index + 1).is_some_and(u8::is_ascii_lowercase)))
        {
            result.push(' ');
        }
        result.push(ch);
    }
    result
}

#[derive(Debug)]
enum Operand<'a> {
    Tag(&'a str),
    Dint(i32),
    Bool(bool),
}

impl Operand<'_> {
    fn render(&self, vendor: Vendor) -> String {
        match self {
            Self::Tag(name) if vendor == Vendor::Siemens => format!("#{name}"),
            Self::Tag(name) => (*name).to_owned(),
            Self::Dint(value) if vendor != Vendor::Rockwell => format!("DINT#{value}"),
            Self::Dint(value) => value.to_string(),
            Self::Bool(true) => "TRUE".into(),
            Self::Bool(false) => "FALSE".into(),
        }
    }
}

fn operand<'a>(
    text: &str,
    source: Vendor,
    tags: &SymbolTable<'a>,
    available: &BTreeSet<&str>,
) -> Result<(Operand<'a>, DataType), BuildError> {
    let upper = text.to_ascii_uppercase();
    match upper.as_str() {
        "TRUE" => return Ok((Operand::Bool(true), DataType::Bool)),
        "FALSE" => return Ok((Operand::Bool(false), DataType::Bool)),
        _ => {}
    }
    if upper.starts_with("DINT#")
        || text.starts_with('-')
        || text.starts_with(|ch: char| ch.is_ascii_digit())
    {
        let number = upper.strip_prefix("DINT#").unwrap_or(&upper);
        let value = number.parse::<i32>().map_err(|_| {
            BuildError::new("dint_out_of_range", "Literal must fit in signed DINT.")
        })?;
        if source == Vendor::Rockwell && upper.starts_with("DINT#") {
            return Err(BuildError::new(
                "invalid_dint_literal",
                "Logix DINT literals use plain decimal syntax in this profile.",
            ));
        }
        return Ok((Operand::Dint(value), DataType::Dint));
    }
    let tag = tags.resolve_symbol(text, source)?;
    if !available.contains(tag.name.as_str()) {
        return Err(BuildError::new(
            "read_before_assignment",
            format!("Tag must be assigned before use: {}", tag.name),
        ));
    }
    Ok((Operand::Tag(&tag.name), tag.kind))
}

enum Expression<'a> {
    Copy(Operand<'a>),
    Not(Operand<'a>),
    Binary(Operand<'a>, String, Operand<'a>),
}

pub(crate) struct Rule<'a> {
    target: &'a str,
    expression: Expression<'a>,
}

fn expression<'a>(
    captures: &Captures<'_>,
    source: Vendor,
    tags: &SymbolTable<'a>,
    available: &BTreeSet<&str>,
) -> Result<(Expression<'a>, DataType), BuildError> {
    let (left, left_type) = operand(&captures["left"], source, tags, available)?;
    match (captures.name("unary"), captures.name("binary")) {
        (Some(_), Some(_)) => Err(BuildError::new(
            "compound_expression",
            "Use a separate temporary tag for a compound expression.",
        )),
        (Some(_), None) if left_type == DataType::Bool => {
            Ok((Expression::Not(left), DataType::Bool))
        }
        (Some(_), None) => Err(BuildError::new("type_mismatch", "NOT requires BOOL.")),
        (None, Some(binary)) => {
            let operator = binary.as_str().to_ascii_uppercase();
            let (right, right_type) = operand(&captures["right"], source, tags, available)?;
            if left_type != right_type {
                return Err(BuildError::new(
                    "type_mismatch",
                    "Operands must have matching types.",
                ));
            }
            let required_type = match operator.as_str() {
                "AND" | "OR" | "XOR" => DataType::Bool,
                "=" | "<>" => left_type,
                _ => DataType::Dint,
            };
            if required_type != left_type {
                return Err(BuildError::new(
                    "type_mismatch",
                    format!("{operator} requires {required_type}."),
                ));
            }
            Ok((Expression::Binary(left, operator, right), DataType::Bool))
        }
        (None, None) => Ok((Expression::Copy(left), left_type)),
    }
}

pub(crate) fn parse_body<'a>(
    project: &Project,
    tags: &SymbolTable<'a>,
) -> Result<Vec<Rule<'a>>, BuildError> {
    let mut available: BTreeSet<&str> = tags
        .0
        .values()
        .filter(|tag| tag.role == Role::Input)
        .map(|tag| tag.name.as_str())
        .collect();
    let mut rules = Vec::new();
    // Python's splitlines also accepts the explicit line separators below.
    let body = project
        .body
        .strip_prefix('\u{feff}')
        .unwrap_or(&project.body)
        .replace("\r\n", "\n");
    for (index, line) in body
        .split([
            '\n', '\r', '\u{000b}', '\u{000c}', '\u{001c}', '\u{001d}', '\u{001e}', '\u{0085}',
            '\u{2028}', '\u{2029}',
        ])
        .enumerate()
    {
        // Python's strip also removes the ASCII information separators.
        let line =
            line.trim_matches(|ch: char| ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch));
        if line.is_empty() || (index == 0 && line == DRAFT_HEADER) {
            continue;
        }
        let number = index + 1;
        let parsed = STATEMENT.captures(line).ok_or_else(|| {
            BuildError::new(
                "unsupported_statement",
                "unsupported statement; expected one simple assignment.",
            )
            .at(number)
        })?;
        let target = tags
            .resolve_symbol(&parsed["target"], project.source)
            .map_err(|e| e.at(number))?;
        if available.contains(target.name.as_str()) {
            return Err(BuildError::new(
                "invalid_assignment",
                format!("Input or previously assigned tag: {}", target.name),
            )
            .at(number));
        }
        let (expression, kind) =
            expression(&parsed, project.source, tags, &available).map_err(|e| e.at(number))?;
        if target.kind != kind {
            return Err(BuildError::new(
                "type_mismatch",
                format!("{} requires {}, got {}.", target.name, target.kind, kind),
            )
            .at(number));
        }
        available.insert(&target.name);
        rules.push(Rule {
            target: &target.name,
            expression,
        });
    }
    let missing = project
        .tags
        .iter()
        .filter(|tag| tag.role == Role::Output && !available.contains(tag.name.as_str()))
        .map(|tag| tag.name.as_str())
        .collect::<Vec<_>>();
    if !missing.is_empty() {
        return Err(BuildError::new(
            "unassigned_output",
            format!(
                "Outputs without a cyclic assignment: {}",
                missing.join(", ")
            ),
        ));
    }
    Ok(rules)
}

pub(crate) fn render(
    project: &Project,
    rules: &[Rule<'_>],
    vendor: Vendor,
) -> Result<String, fmt::Error> {
    let mut output = format!("{DRAFT_HEADER}\n");
    if vendor != Vendor::Rockwell {
        if vendor == Vendor::Siemens {
            writeln!(output, "FUNCTION_BLOCK \"{}\"", project.name)?;
        } else {
            writeln!(output, "FUNCTION_BLOCK {}", project.name)?;
        }
        for (role, section) in [
            (Role::Input, "VAR_INPUT"),
            (Role::Output, "VAR_OUTPUT"),
            (Role::Temp, "VAR_TEMP"),
        ] {
            let mut declarations = project
                .tags
                .iter()
                .filter(|tag| tag.role == role)
                .peekable();
            if declarations.peek().is_some() {
                writeln!(output, "{section}")?;
                for tag in declarations {
                    writeln!(output, "    {} : {};", tag.name, tag.kind)?;
                }
                output.push_str("END_VAR\n");
            }
        }
        if vendor == Vendor::Siemens {
            output.push_str("BEGIN\n");
        }
        output.push('\n');
    }
    for rule in rules {
        let target = Operand::Tag(rule.target).render(vendor);
        match &rule.expression {
            Expression::Copy(left) => writeln!(output, "{target} := {};", left.render(vendor)),
            Expression::Not(left) => writeln!(output, "{target} := NOT {};", left.render(vendor)),
            Expression::Binary(left, operator, right) => writeln!(
                output,
                "{target} := {} {operator} {};",
                left.render(vendor),
                right.render(vendor)
            ),
        }?;
    }
    if vendor != Vendor::Rockwell {
        output.push_str("END_FUNCTION_BLOCK\n");
    }
    Ok(output)
}
