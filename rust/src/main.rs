//! Command line and MCP stdio front end of the portable compiler.

use clap::{Parser, Subcommand};
use rmcp::{
    RoleServer, ServerHandler, ServiceExt,
    handler::server::{router::tool::ToolRouter, wrapper::Parameters},
    model::{
        CallToolResult, ContentBlock, Implementation, ProgressNotificationParam,
        ServerCapabilities, ServerConfig,
    },
    service::RequestContext,
    tool, tool_handler, tool_router,
};
use rosetta_engineering::{BuildOptions, Project, TRADEMARK, Vendor, build_project, object};
use schemars::JsonSchema;
use serde::Deserialize;
use std::{
    error::Error,
    fs,
    io::{self, Write},
    path::{Path, PathBuf},
    process::ExitCode,
};

#[derive(Parser)]
#[command(version, about)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Generate PLC drafts and optional HMI artifacts.
    Build {
        spec: PathBuf,
        /// New directory for generated artifacts. Without this flag, write JSON to stdout.
        #[arg(long)]
        output: Option<PathBuf>,
        /// Select an output vendor. Defaults to all three vendors.
        #[arg(long, value_enum)]
        target: Vec<Vendor>,
        /// Omit HMI artifacts from the result.
        #[arg(long)]
        no_hmi: bool,
    },
    /// Print the MCP input JSON Schema.
    Schema,
    /// Start the offline engineering MCP server on stdio.
    Mcp,
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
struct BuildRequest {
    #[serde(deserialize_with = "object")]
    project: Project,
    #[serde(default)]
    options: BuildOptions,
    /// Include the full files in text content for clients without structured output.
    #[serde(default)]
    text_artifacts: bool,
}

#[derive(Clone)]
struct EngineeringServer {
    tool_router: ToolRouter<Self>,
}

#[tool_router]
impl EngineeringServer {
    #[tool(
        name = "plc_build_engineering_project",
        description = "Validate a standard-process routine and build ABB ST, Siemens SCL, Logix ST, tag inventory, and optional HMI files. Select targets to reduce output.",
        annotations(
            read_only_hint = true,
            destructive_hint = false,
            idempotent_hint = true,
            open_world_hint = false
        )
    )]
    async fn build(
        &self,
        Parameters(request): Parameters<BuildRequest>,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        report_progress(&context, 1.0, "Engineering build started").await;
        let artifacts = build_project(&request.project, &request.options);
        let status = if artifacts.is_ok() {
            "Engineering build complete"
        } else {
            "Engineering build failed"
        };
        report_progress(&context, 2.0, status).await;
        match artifacts {
            Ok(artifacts) => {
                let structured = serde_json::json!(artifacts);
                let text = if request.text_artifacts {
                    structured.to_string()
                } else {
                    format!(
                        "{TRADEMARK} | Generated: {}",
                        artifacts
                            .keys()
                            .map(String::as_str)
                            .collect::<Vec<_>>()
                            .join(", ")
                    )
                };
                let mut result = CallToolResult::success(vec![ContentBlock::text(text)]);
                result.structured_content = Some(structured);
                result
            }
            Err(error) => CallToolResult::structured_error(serde_json::json!(error)),
        }
    }
}

async fn report_progress(context: &RequestContext<RoleServer>, step: f64, status: &str) {
    if let Some(token) = context.meta.get_progress_token() {
        let progress = ProgressNotificationParam::new(token, step)
            .with_total(2.0)
            .with_message(format!("{TRADEMARK} | {status}"));
        let _ = context.peer.notify_progress(progress).await;
    }
}

#[tool_handler(router = self.tool_router)]
impl ServerHandler for EngineeringServer {
    fn get_info(&self) -> ServerConfig {
        ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
            .with_server_info(Implementation::new(
                "rosetta-engineering",
                env!("CARGO_PKG_VERSION"),
            ))
            .with_instructions(
                "Offline draft generation. Use the vendor IDE to compile and verify the files.",
            )
    }
}

fn write_artifacts(output: &Path, artifacts: rosetta_engineering::Artifacts) -> io::Result<()> {
    fs::create_dir(output)?;
    let mut written = Vec::new();
    let result = artifacts.into_iter().try_for_each(|(name, content)| {
        let path = output.join(name);
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)?;
        written.push(path);
        file.write_all(content.as_bytes())
    });
    if result.is_err() {
        for file in written {
            let _ = fs::remove_file(file);
        }
        let _ = fs::remove_dir(output);
    }
    result
}

async fn run(cli: Cli) -> Result<(), Box<dyn Error>> {
    match cli.command {
        Command::Build {
            spec,
            output,
            target,
            no_hmi,
        } => {
            let text = fs::read(spec)?;
            let mut input = serde_json::Deserializer::from_slice(&text);
            let project: Project = object(&mut input)?;
            input.end()?;
            let options = BuildOptions {
                targets: (!target.is_empty()).then_some(target),
                include_hmi: !no_hmi,
            };
            let artifacts = build_project(&project, &options)?;
            if let Some(output) = output {
                write_artifacts(&output, artifacts)?;
            } else {
                serde_json::to_writer(io::stdout().lock(), &artifacts)?;
                println!();
            }
        }
        Command::Schema => println!(
            "{}",
            serde_json::to_string_pretty(&schemars::schema_for!(BuildRequest))?
        ),
        Command::Mcp => {
            let server = EngineeringServer {
                tool_router: EngineeringServer::tool_router(),
            };
            server
                .serve(rmcp::transport::stdio())
                .await?
                .waiting()
                .await?;
        }
    }
    Ok(())
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    match run(Cli::parse()).await {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::from(2)
        }
    }
}
