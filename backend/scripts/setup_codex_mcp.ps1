[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$ApiBaseUrl = "http://127.0.0.1:8000/api/v1"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function ConvertTo-TomlString {
    param([Parameter(Mandatory = $true)][string]$Value)

    $escaped = $Value.Replace("\", "\\").Replace('"', '\"')
    return '"' + $escaped + '"'
}

$backendRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$projectRoot = (Resolve-Path (Join-Path $backendRoot "..")).Path
$pythonPath = Join-Path $backendRoot ".venv\Scripts\python.exe"
$configDirectory = Join-Path $projectRoot ".codex"
$configPath = Join-Path $configDirectory "config.toml"

if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw "Backend virtual environment not found at '$pythonPath'. Create it and install backend dependencies first."
}

$uri = $null
if (-not [Uri]::TryCreate($ApiBaseUrl, [UriKind]::Absolute, [ref]$uri)) {
    throw "ApiBaseUrl must be an absolute URL."
}
if ($uri.Scheme -ne "http" -or -not $uri.IsLoopback) {
    throw "The local MCP release accepts only a loopback HTTP API URL."
}
$normalizedApiBaseUrl = $ApiBaseUrl.TrimEnd("/")

& $pythonPath -c "import mcp"
if ($LASTEXITCODE -ne 0) {
    throw 'The MCP SDK is unavailable. From backend, run: .\.venv\Scripts\python.exe -m pip install -e ".[dev]"'
}

if (Test-Path -LiteralPath $configPath) {
    throw "Project Codex config already exists at '$configPath'. Merge the SkillProof tables from '.codex\config.example.toml' instead of overwriting it."
}

$pythonToml = ConvertTo-TomlString $pythonPath
$backendToml = ConvertTo-TomlString $backendRoot
$apiToml = ConvertTo-TomlString $normalizedApiBaseUrl
$content = @"
[mcp_servers.skillproof]
enabled = true
required = true
command = $pythonToml
args = ["-m", "app.mcp"]
cwd = $backendToml
env = { SKILLPROOF_API_BASE_URL = $apiToml }
startup_timeout_sec = 10
tool_timeout_sec = 30
enabled_tools = [
  "check_skillproof_health",
  "start_repository_scan",
  "get_scan_status",
  "list_scan_evidence",
  "get_evidence_item",
]
default_tools_approval_mode = "writes"

[mcp_servers.skillproof.tools.start_repository_scan]
approval_mode = "prompt"
"@

if ($PSCmdlet.ShouldProcess($configPath, "Create project-scoped Codex MCP configuration")) {
    New-Item -ItemType Directory -Path $configDirectory -Force | Out-Null
    [System.IO.File]::WriteAllText(
        $configPath,
        $content + [Environment]::NewLine,
        [System.Text.UTF8Encoding]::new($false)
    )
    Write-Host "Created $configPath"
    Write-Host "Restart Codex, start the FastAPI service, then inspect the skillproof server with /mcp."
}
else {
    Write-Host "No changes made."
}
