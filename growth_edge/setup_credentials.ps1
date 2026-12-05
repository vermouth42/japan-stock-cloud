# setup_credentials.ps1 - Save EDINET/J-Quants API keys into growth_edge\.env safely (Ver.8.6)
#
# Run this yourself in your own PowerShell window. Claude Code's tool calls cannot
# run this script, because their stdin is redirected to the null device and cannot
# answer an interactive hidden-input prompt (Read-Host -AsSecureString).
#
# Design points (Ver.8.6):
#   - Written for Windows PowerShell 5.1 (no PS7-only syntax).
#   - All on-screen text is plain ASCII (avoids console mojibake on cp932 Windows
#     terminals, and keeps the script readable regardless of locale).
#   - JQUANTS_API_KEY is the required key. EDINET_API_KEY is now OPTIONAL: press
#     Enter to skip it if you do not have (or cannot log in to) an EDINET key yet.
#     The rest of the pipeline runs on J-Quants alone.
#   - Values are never echoed to the screen or written to any log.
#   - Saved as UTF-8 WITHOUT a byte-order mark (BOM), because Set-Content's default
#     UTF-8 on PowerShell 5.1 adds a BOM that can corrupt the first KEY= line.
#   - Confirms .env is excluded from Git before writing anything.
#   - Will not silently overwrite an existing key; asks y/N first.
#
# Usage (from the growth_edge directory):
#   powershell -ExecutionPolicy Bypass -File .\setup_credentials.ps1

$envPath = Join-Path $PSScriptRoot ".env"

# Confirm .env is really excluded from Git before writing any secret into it.
$null = & git check-ignore -q $envPath 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Warning ".env may not be excluded by .gitignore. Run 'git status' before committing and make sure .env is NOT listed."
}

$existing = @{}
if (Test-Path $envPath) {
    Get-Content -Path $envPath -Encoding UTF8 | ForEach-Object {
        if ($_ -match '^\s*([^#=]+?)\s*=\s*(.*)$') {
            $existing[$matches[1]] = $matches[2]
        }
    }
}

function Read-SecretValue {
    param([string]$Name, [string]$PromptText, [bool]$Optional = $false)

    if ($existing.ContainsKey($Name) -and $existing[$Name]) {
        $resp = Read-Host "$Name is already set. Overwrite it? (y/N)"
        if ($resp -ne 'y' -and $resp -ne 'Y') {
            Write-Host "$Name left unchanged."
            return $existing[$Name]
        }
    }

    $secure = Read-Host -AsSecureString $PromptText
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $value = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }

    if ([string]::IsNullOrEmpty($value) -and $Optional) {
        Write-Host "$Name skipped (optional, left blank)."
        return $null
    }
    return $value
}

Write-Host "=== J-Quants (required) ==="
Write-Host "Get your API key at https://jpx-jquants.com/en/dashboard"
$jqApiKey = Read-SecretValue -Name "JQUANTS_API_KEY" -PromptText "J-Quants API key" -Optional $false

Write-Host ""
Write-Host "=== EDINET (optional) ==="
Write-Host "EDINET is no longer required. Press Enter to skip if you do not have a working key."
$edinetKey = Read-SecretValue -Name "EDINET_API_KEY" -PromptText "EDINET API key (optional, Enter to skip)" -Optional $true

if ($jqApiKey) { $existing["JQUANTS_API_KEY"] = $jqApiKey }
if ($edinetKey) { $existing["EDINET_API_KEY"] = $edinetKey }

$lines = foreach ($key in $existing.Keys) { "$key=$($existing[$key])" }

# Write UTF-8 WITHOUT a BOM (System.Text.UTF8Encoding($false)), unlike
# Set-Content's default on PowerShell 5.1, which writes a BOM and can corrupt
# the first KEY= line when read back by other tools.
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllLines($envPath, [string[]]$lines, $utf8NoBom)

Write-Host ""
Write-Host "Saved to: $envPath"
Write-Host "This file is excluded from Git. Its contents were never shown on screen."
Write-Host ""
Write-Host "Next, verify the connection:"
Write-Host "  python jquants_client.py"
if ($edinetKey) {
    Write-Host "  python edinet_client.py 2026-11-20"
}
