# setup_credentials.ps1 — EDINET/J-Quants認証情報をgrowth_edge/.envへ安全に保存する(Ver.8.5)
#
# **このスクリプトは本人が自分の端末のPowerShellで直接実行すること。**
# Claude Codeのツール経由では(標準入力が塞がれているため)実行できない設計にしている。
#
# - 入力時にキーを画面表示しない(Read-Host -AsSecureString)
# - 保存先はgrowth_edge/.env(.gitignoreで除外済み、コミットされない)
# - 既存の値がある場合は上書き前に確認する(不用意な上書きを防ぐ)
# - このスクリプト自身は値をログに出力しない
#
# 実行方法(このファイルがあるgrowth_edge/ディレクトリで):
#   powershell -ExecutionPolicy Bypass -File .\setup_credentials.ps1

$envPath = Join-Path $PSScriptRoot ".env"

# .gitignoreで本当に除外されているか確認する(安全確認)
$gitCheck = & git check-ignore -q $envPath 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Warning ".envが.gitignoreで除外されているか確認できませんでした。コミット前に`git status`で.envが含まれていないことを必ず確認してください。"
}

$existing = @{}
if (Test-Path $envPath) {
    Get-Content $envPath | ForEach-Object {
        if ($_ -match '^\s*([^#=]+?)\s*=\s*(.*)$') {
            $existing[$matches[1]] = $matches[2]
        }
    }
}

function Read-SecretValue {
    param([string]$Name, [string]$PromptText)

    if ($existing.ContainsKey($Name) -and $existing[$Name]) {
        $resp = Read-Host "$Name は既に設定済みです。上書きしますか？ (y/N)"
        if ($resp -ne 'y' -and $resp -ne 'Y') {
            Write-Host "$Name は変更しません。"
            return $existing[$Name]
        }
    }
    $secure = Read-Host -AsSecureString $PromptText
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        return [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

Write-Host "=== EDINET ==="
$edinetKey = Read-SecretValue -Name "EDINET_API_KEY" -PromptText "EDINET APIキー(マイページで発行したサブスクリプションキー)"

Write-Host ""
Write-Host "=== J-Quants ==="
Write-Host "(Ver.8.5: J-QuantsはAPIキー方式(v2)に移行しました。https://jpx-jquants.com/en/dashboard でAPIキーを発行してください)"
$jqApiKey = Read-SecretValue -Name "JQUANTS_API_KEY" -PromptText "J-Quants APIキー"

$existing["EDINET_API_KEY"] = $edinetKey
$existing["JQUANTS_API_KEY"] = $jqApiKey

$lines = foreach ($key in $existing.Keys) { "$key=$($existing[$key])" }
Set-Content -Path $envPath -Value $lines -Encoding utf8 -Force

Write-Host ""
Write-Host "保存しました: $envPath"
Write-Host "このファイルはGit管理対象外です(.gitignore済み)。内容は画面にも表示していません。"
Write-Host ""
Write-Host "次に、以下を実行して実際の接続を確認してください:"
Write-Host "  python edinet_client.py 2026-11-20"
Write-Host "  python jquants_client.py"
