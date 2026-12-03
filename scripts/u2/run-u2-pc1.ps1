#Requires -Version 5.1
<#
.SYNOPSIS
  U2: ventana TEMPORAL de acceso remoto (relay piloto <-> PC1). PC1 actua SOLO como servidor: ELSA local + agente
  saliente. La validacion funcional se hace desde OTRO computador. Procedimiento de D2.7 con las correcciones de I01.2.

.DESCRIPTION
  - Credencial NUEVA del nodo: 32 bytes aleatorios (43 caracteres base64url) SOLO en memoria. Solo su SHA-256 sale de
    este proceso, por el portapapeles, para pegarlo en Render. El token no se muestra, no va a Render, no se escribe en
    .env, archivos ni logs; se entrega al agente solo por el entorno de su proceso.
  - Sin puertos abiertos: ELSA escucha en 127.0.0.1 y el agente sale hacia Render (ADR 0029, 0032).
  - Sin navegador ni Claude en PC1 durante la ventana. Arranque con mas de 5320 MB libres; parada del Modo ELSA si la
    RAM baja de 1024 MB.
  - No toca Materiales, migraciones, permisos, .env ni Render (las variables las cambia el operador en el panel).
  - Veredicto (I01.2): lo decide `python -m elsa.pc1.u2_verdict`. Solo SATISFACTORIA (todos los controles
    obligatorios aprobados: arranque, acceso, R-a..R-e, detencion y restauracion) sale con 0. INSATISFACTORIA sale con
    3; BLOQUEADA o INCOMPLETA, con 2; una parada operativa antes de la ventana, con 1.

  - Modo generativo (-Generative, I01.3, ADR 0043): Phi (llama-server) en lugar de BGE-M3, nunca los dos. Phi se
    carga solo con mas de 5120 MB libres, con el perfil validado en R1.D (contexto 2560, salida 512, temperatura 0);
    despues arranca Start-ElsaMode.ps1 -Generative. La RAM se vigila igual y al final se detienen ELSA y Phi. Se
    anaden tres controles obligatorios (G-a, G-b, G-c): respuestas realmente redactadas y validadas, pregunta sin
    evidencia no redactada y existencias solo desde Materiales. Sin -Generative, el comportamiento es el de siempre.

  Registro fuera del repositorio: %LOCALAPPDATA%\ELSA\u2\run-<fecha>\ (log.txt, summary.json, ram.csv).

.PARAMETER ExpectedHead
  SHA completo de main desplegado en el relay piloto y presente en PC1.
.PARAMETER RelayUrl
  URL publica del relay piloto.
.PARAMETER PrecheckOnly
  Solo comprobaciones de lectura (git, procesos, puerto y codigo del relay). No genera credencial ni arranca nada.
.PARAMETER Generative
  Ventana con Phi sobre la BOM publicada (sin BGE-M3). Exige -LlmModelPath y -LlamaServerPath, o las variables
  ELSA_LLM_MODEL_PATH y ELSA_LLAMA_SERVER_PATH.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\u2\run-u2-pc1.ps1 -ExpectedHead <sha>
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\u2\run-u2-pc1.ps1 -ExpectedHead <sha> -Generative -LlmModelPath <gguf> -LlamaServerPath C:\llama.cpp\llama-server.exe
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidatePattern('^[0-9a-f]{40}$')][string]$ExpectedHead,
    [ValidatePattern('^https://')][string]$RelayUrl = 'https://elsa-relay-pilot.onrender.com',
    [ValidatePattern('^[A-Za-z0-9._-]{1,64}$')][string]$NodeId = 'pc1-pilot',
    [ValidateRange(10, 90)][int]$WindowMinutes = 45,
    [switch]$PrecheckOnly,
    [switch]$Generative,
    [string]$LlmModelPath = $env:ELSA_LLM_MODEL_PATH,
    [string]$LlamaServerPath = $env:ELSA_LLAMA_SERVER_PATH
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Py = Join-Path $Repo '.venv\Scripts\python.exe'
$StartMB = 5120; $ApiOverheadMB = 200; $StopMB = 1024
$Browsers = @('chrome', 'msedge', 'firefox', 'brave', 'opera')
$RequiredChecks = @('R-a', 'R-b', 'R-c', 'R-d', 'R-e')
if ($Generative) { $RequiredChecks += @('G-a', 'G-b', 'G-c') }
$LlmContextTokens = 2560   # perfil de Phi validado en R1.D; el n_ctx real de llama-server se comprueba
$RunDir = Join-Path $env:LOCALAPPDATA ('ELSA\u2\run-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $RunDir -Force | Out-Null
$Log = Join-Path $RunDir 'log.txt'
$Summary = [ordered]@{ started = (Get-Date).ToString('s'); expected_head = $ExpectedHead; required_checks = $RequiredChecks
    gates = $null; startup_ok = $null; node_registered_ok = $null; access_ok = $null; no_account_rejected_ok = $null; access_detail = $null; ram_stop = $false; ram_min_mb = $null
    checks = @(); stopped_ok = $null; restoration_ok = $null; restore_pending = $false; restore = $null; verdict = $null; verdict_reasons = @()
    stop_reason = $null; finished = $null; writes = 'NINGUNA'
    mode = $(if ($Generative) { 'generative' } else { 'semantic' }); llm_started = $null; llm_stopped_ok = $null; generation_validated = $null }
Add-Type -AssemblyName Microsoft.VisualBasic
$CI = New-Object Microsoft.VisualBasic.Devices.ComputerInfo
function Get-AvailMB { [math]::Round($CI.AvailablePhysicalMemory / 1MB) }
function Write-Log([string]$Message, [string]$Level = 'INFO') {
    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'HH:mm:ss'), $Level, $Message
    Add-Content -Path $Log -Value $line -Encoding UTF8
    $c = 'Gray'; if ($Level -eq 'PASS') { $c = 'Green' } elseif ($Level -in @('FAIL', 'STOP')) { $c = 'Red' } elseif ($Level -eq 'WARN') { $c = 'Yellow' }
    Write-Host $line -ForegroundColor $c
}
function Save-Summary { $Summary.finished = (Get-Date).ToString('s'); $Summary | ConvertTo-Json -Depth 6 | Out-File (Join-Path $RunDir 'summary.json') -Encoding utf8 }
$Script:NodeToken = $null
$Script:RenderTouched = $false
$Script:NodeStarted = $false
function Clear-Secrets {
    Remove-Item Env:ELSA_AGENT_NODE_TOKEN -ErrorAction SilentlyContinue
    if ($Script:NodeToken) { $Script:NodeToken.Dispose(); $Script:NodeToken = $null }
    try { Set-Clipboard -Value ' ' } catch { }
}
function Stop-ElsaNode {
    try { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Repo 'scripts\Stop-ElsaMode.ps1') | Out-Null } catch { }
    $end = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $end) {
        $listening = Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue
        $uvicorn = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | Where-Object { [string]$_.CommandLine -match 'uvicorn.+elsa\.main|elsa\.pc1|elsa\.agent' })
        if (-not $listening -and $uvicorn.Count -eq 0) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}
# Modo generativo: Phi se detiene con su script y se verifica que no quede llama-server ni el puerto 8080.
$Script:LlmStarted = $false
function Stop-ElsaPhi {
    Push-Location $Repo
    try { & (Join-Path $Repo 'scripts\Stop-ElsaLlm.ps1') | Out-Null } catch { } finally { Pop-Location }
    $end = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $end) {
        if (-not (Get-Process llama-server -ErrorAction SilentlyContinue) -and -not (Get-NetTCPConnection -State Listen -LocalPort 8080 -ErrorAction SilentlyContinue)) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}
$Script:RestoreShown = $false
function Show-Restore {
    $Script:RestoreShown = $true
    Write-Host ''
    Write-Host '== RESTAURACION DE RENDER (D2.7 11.2): elsa-relay-pilot -> Environment -> "Save and deploy" ==' -ForegroundColor Yellow
    Write-Host '   ELSA_AUTH_PROVIDER=fake | ELSA_ASSISTANT_EXECUTION_MODE=local | ELSA_RELAY_ENABLED=false | ELSA_WEB_UI_ENABLED=false'
    Write-Host '   ELIMINAR: ELSA_RELAY_NODE_ID, ELSA_RELAY_NODE_TOKEN_SHA256, ELSA_MATERIALS_SUPABASE_URL, ELSA_MATERIALS_API_KEY'
}
# Lectura tecla a tecla con vigilancia opcional de RAM. Sin consola real, pregunta de la forma clasica.
function Read-Answer([string]$Prompt, [datetime]$Until, [switch]$WatchRam) {
    if ([Console]::IsInputRedirected) { return @{ text = (Read-Host $Prompt) } }
    Write-Host -NoNewline "$Prompt "
    $buf = ''
    while ($true) {
        if ($WatchRam) { $freeNow = Get-AvailMB; if ($freeNow -lt $StopMB) { Write-Host ''; return @{ stop = 'memoria'; free = $freeNow } } }
        if ((Get-Date) -gt $Until) { Write-Host ''; return @{ stop = 'plazo' } }
        if ([Console]::KeyAvailable) {
            $key = [Console]::ReadKey($true)
            if ($key.Key -eq 'Enter') { Write-Host ''; return @{ text = $buf } }
            elseif ($key.Key -eq 'Backspace') { if ($buf.Length -gt 0) { $buf = $buf.Substring(0, $buf.Length - 1); Write-Host -NoNewline "`b `b" } }
            elseif ([int]$key.KeyChar -ge 32) { $buf += $key.KeyChar; Write-Host -NoNewline $key.KeyChar }
        } else { Start-Sleep -Milliseconds 250 }
    }
}
function Ask-Choice([string]$Prompt, [string[]]$Allowed, [int]$Minutes) {
    $until = (Get-Date).AddMinutes($Minutes)
    while ($true) {
        $rd = Read-Answer $Prompt $until
        if ($rd.ContainsKey('stop')) { return $null }
        $value = ([string]$rd.text).Trim().ToLower()
        if ($value -in $Allowed) { return $value }
    }
}
function Invoke-Status([string]$Method, [string]$Url, [string]$Body = $null) {
    try {
        if ($Body) { $r = Invoke-WebRequest -Method $Method -Uri $Url -Body $Body -ContentType 'application/json' -UseBasicParsing -TimeoutSec 90 }
        else { $r = Invoke-WebRequest -Method $Method -Uri $Url -UseBasicParsing -TimeoutSec 90 }
        return @{ code = [int]$r.StatusCode; text = [Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray()) }
    } catch {
        $code = $(if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { -1 })
        return @{ code = $code; text = '' }
    }
}
# Registro EFECTIVO del nodo en el log ACTUAL del agente: una linea JSON con event/message = node_registered, el node_id
# esperado y una fecha no anterior al arranque de esta ventana (margen de 5 s por relojes). Lineas ilegibles se ignoran.
function Test-NodeRegistered([string]$Path, [string]$Node, [datetime]$SinceUtc) {
    if (-not (Test-Path $Path)) { return $false }
    try {
        $fs = [IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite')
        try { $reader = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8); $text = $reader.ReadToEnd() } finally { $fs.Dispose() }
    } catch { return $false }
    foreach ($line in ($text -split '\r?\n')) {
        if (-not $line.Contains('node_registered')) { continue }
        try { $entry = $line | ConvertFrom-Json } catch { continue }
        $names = @($entry.PSObject.Properties.Name)
        $evName = $(if ($names -contains 'event') { [string]$entry.event } elseif ($names -contains 'message') { [string]$entry.message } else { '' })
        if ($evName -ne 'node_registered') { continue }
        if (-not ($names -contains 'node_id') -or [string]$entry.node_id -ne $Node) { continue }
        if (-not ($names -contains 'timestamp')) { continue }
        try { $when = [DateTimeOffset]::Parse([string]$entry.timestamp, [Globalization.CultureInfo]::InvariantCulture).UtcDateTime } catch { continue }
        if ($when -ge $SinceUtc.AddSeconds(-5)) { return $true }
    }
    return $false
}# Parada operativa ANTES de la ventana funcional (precondiciones, gates). Exit 1.
function Stop-U2([string]$Reason) {
    Clear-Secrets
    if ($Script:NodeStarted) { $Summary.stopped_ok = Stop-ElsaNode; Write-Log "Modo ELSA detenido: $($Summary.stopped_ok)" $(if ($Summary.stopped_ok) { 'PASS' } else { 'FAIL' }) }
    if ($Script:LlmStarted) { $Summary.llm_stopped_ok = Stop-ElsaPhi; Write-Log "Phi detenido: $($Summary.llm_stopped_ok)" $(if ($Summary.llm_stopped_ok) { 'PASS' } else { 'FAIL' }) }
    if ($Script:RenderTouched) { $Summary.restore_pending = $true }
    $Summary.stop_reason = $Reason; Write-Log "PARADA: $Reason" 'STOP'
    if ($Script:RenderTouched) { Write-Log 'Render ya se modifico: restauralo con la tabla siguiente.' 'WARN'; Show-Restore }
    $Summary.verdict = 'PARADA OPERATIVA'
    Save-Summary; exit 1
}
# Veredicto unico, decidido por la politica versionada en Python.
function Complete-U2 {
    Save-Summary
    $summaryPath = Join-Path $RunDir 'summary.json'
    $verdict = $null
    try { $verdict = (& $Py -m elsa.pc1.u2_verdict $summaryPath | Select-Object -Last 1) | ConvertFrom-Json } catch { }
    if ($null -eq $verdict) { $verdict = [pscustomobject]@{ verdict = 'INCOMPLETA'; exit_code = 2; reasons = @('no se pudo calcular el veredicto') } }
    $Summary.verdict = $verdict.verdict; $Summary.verdict_reasons = @($verdict.reasons)
    Save-Summary
    $lvl = $(if ($verdict.verdict -eq 'SATISFACTORIA') { 'PASS' } else { 'WARN' })
    Write-Log ("U2: {0}{1}" -f $verdict.verdict, $(if (@($verdict.reasons).Count) { ' - ' + (@($verdict.reasons) -join '; ') } else { '' })) $lvl
    Write-Host "Registro: $RunDir" -ForegroundColor Green
    exit [int]$verdict.exit_code
}

Write-Host ''
Write-Host '=== U2 | acceso remoto temporal (PC1 solo como servidor) ===' -ForegroundColor Cyan
Write-Log "Registro: $RunDir"

# ------------------------------------------------------------------ 1. precondiciones (solo lectura)
if (-not (Test-Path $Py)) { Stop-U2 "no existe el entorno del repositorio ($Py)" }
$head = (& git -C $Repo rev-parse HEAD).Trim(); $branch = (& git -C $Repo rev-parse --abbrev-ref HEAD).Trim()
if ($head -ne $ExpectedHead) { Stop-U2 "HEAD $head distinto del esperado $ExpectedHead (git switch main; git pull --ff-only)" }
if ($branch -ne 'main') { Stop-U2 "rama $branch; se espera main" }
if (& git -C $Repo status --porcelain) { Stop-U2 'el arbol de trabajo tiene cambios locales' }
if (Get-Process llama-server -ErrorAction SilentlyContinue) { Stop-U2 'llama-server (Phi) esta en marcha: no convive con BGE-M3' }
if (Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue) { Stop-U2 'el puerto 8000 ya esta en uso (Modo ELSA u otra API)' }
Write-Log "git: main @ $head, arbol limpio; sin llama-server; puerto 8000 libre" 'PASS'
if ($Generative) {
    if (-not $LlmModelPath -or -not (Test-Path -LiteralPath $LlmModelPath)) { Stop-U2 'modo generativo: falta el modelo GGUF (-LlmModelPath o ELSA_LLM_MODEL_PATH)' }
    if (-not $LlamaServerPath -or -not (Test-Path -LiteralPath $LlamaServerPath)) { Stop-U2 'modo generativo: falta llama-server (-LlamaServerPath o ELSA_LLAMA_SERVER_PATH)' }
    if (Get-NetTCPConnection -State Listen -LocalPort 8080 -ErrorAction SilentlyContinue) { Stop-U2 'modo generativo: el puerto 8080 de llama-server ya esta en uso' }
    Write-Log 'modo generativo: modelo y llama-server presentes; puerto 8080 libre (Phi sin BGE-M3)' 'PASS'
}

# ------------------------------------------------------------------ 2. el relay sirve el codigo esperado (I01.2: /me y /assets por relay)
$oa = Invoke-Status 'GET' "$RelayUrl/openapi.json"
if ($oa.code -ne 200 -or -not $oa.text.Contains('MaterialSearchBlock') -or -not $oa.text.Contains('DocumentsBlock')) { Stop-U2 'el relay piloto no publica el contrato esperado: despliega el main indicado ("Deploy latest commit")' }
# El relay valida AskResponse en modo estricto: sin GenerationBlock descartaria la redaccion de Phi (ADR 0043).
if ($Generative -and -not $oa.text.Contains('GenerationBlock')) { Stop-U2 'modo generativo: el relay no publica GenerationBlock; despliega el main con A05.2 minimo' }
Write-Log 'relay piloto: contrato publicado (openapi) presente' 'PASS'
if ($PrecheckOnly) { $Summary.verdict = 'PRECHECK OK'; Write-Log 'PrecheckOnly: sin credencial, sin Render, sin BGE-M3 (I01.2 se acredita en los gates, con el relay activo)' 'PASS'; Save-Summary; exit 0 }

# Desde aqui se pide modificar Render: pase lo que pase (plazo, Ctrl+C, error), las instrucciones de restauracion
# se muestran al salir si no se mostraron ya (I01.2, hallazgo 2).
try {

# ------------------------------------------------------------------ 3. credencial NUEVA del nodo (solo en memoria)
$bytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create(); $rng.GetBytes($bytes); $rng.Dispose()
$plain = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
$sha = [Security.Cryptography.SHA256]::Create()
$hash = (-join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($plain)) | ForEach-Object { $_.ToString('x2') })); $sha.Dispose()
$Script:NodeToken = ConvertTo-SecureString $plain -AsPlainText -Force
$tokenLen = $plain.Length; $plain = $null; [Array]::Clear($bytes, 0, $bytes.Length)
Write-Log "credencial nueva del nodo: token de $tokenLen caracteres (solo en memoria), hash de $($hash.Length) hex" 'PASS'
Set-Clipboard -Value $hash
$Script:RenderTouched = $true   # desde que se PIDE el cambio: puede haberse aplicado a medias
Write-Host ''
Write-Host '== CONFIGURA RENDER (elsa-relay-pilot -> Environment -> "Save and deploy", nunca "Save only") ==' -ForegroundColor Yellow
Write-Host '   El HASH del nodo (no el token) esta en el portapapeles de PC1: pegalo en ELSA_RELAY_NODE_TOKEN_SHA256.' -ForegroundColor Yellow
Write-Host '   ELSA_AUTH_PROVIDER=supabase | ELSA_ASSISTANT_EXECUTION_MODE=relay | ELSA_RELAY_ENABLED=true | ELSA_RELAY_NODE_ID=pc1-pilot'
Write-Host '   ELSA_WEB_UI_ENABLED=true | ELSA_MATERIALS_SUPABASE_URL y ELSA_MATERIALS_API_KEY (publicable)'
Write-Host '   Sin cambios: ELSA_ENV=DEV, ELSA_CORS_ORIGINS. Nunca: service_role, contrasenas, JWT, bootstrap, URL de base de datos.'
Write-Host '   Escribe H para ver el hash en pantalla (no es el token). Cierra el navegador de PC1 si lo usaste.'
$until = (Get-Date).AddMinutes(20); $ans = ''
while ($ans -ne 'LISTO') {
    $rd = Read-Answer '   Escribe LISTO cuando el despliegue de Render este Live (o H):' $until
    if ($rd.ContainsKey('stop')) { Stop-U2 'Render no se configuro en 20 min' }
    $ans = ([string]$rd.text).Trim().ToUpper()
    if ($ans -eq 'H') { Write-Host ("   hash: {0} {1} {2} {3}" -f $hash.Substring(0, 16), $hash.Substring(16, 16), $hash.Substring(32, 16), $hash.Substring(48, 16)) }
}
try { Set-Clipboard -Value ' ' } catch { }
$hash = $null
Write-Log 'Render configurado por el operador; portapapeles limpiado'

# ------------------------------------------------------------------ 4. gates de Render (D2.7 8.2), sin credenciales
$ready = Invoke-Status 'GET' "$RelayUrl/api/v1/health/ready"
$authFake = $ready.text -match '"auth":\{[^}]*fake'
$reg = Invoke-Status 'POST' "$RelayUrl/api/v1/relay/node/register" '{}'
$ask = Invoke-Status 'POST' "$RelayUrl/api/v1/assistant/mantenimiento/prensa-ejemplo/ask" '{"question":"gate"}'
$me = Invoke-Status 'GET' "$RelayUrl/api/v1/me"
# I01.2 frente a I01.1 (hallazgo 3): MaterialSearchBlock y DocumentsBlock ya existian en I01.1. Solo el codigo de I01.2
# monta, en modo relay, /me y /assets resueltos por PC1 (operationId me_via_relay / assets_via_relay). Con la
# configuracion segura (modo local) esas rutas no se montan, por eso se comprueba aqui y no en el precheck.
$oaRelay = Invoke-Status 'GET' "$RelayUrl/openapi.json"
$deployI012 = ($oaRelay.code -eq 200) -and $oaRelay.text.Contains('me_via_relay') -and $oaRelay.text.Contains('assets_via_relay')
$Summary.gates = [ordered]@{ ready = $ready.code; auth_fake = $authFake; register_without_credential = $reg.code; ask_without_jwt = $ask.code; me_without_jwt = $me.code; deploy_i01_2 = $deployI012 }
$gatesOk = ($ready.code -eq 200) -and (-not $authFake) -and ($reg.code -eq 401) -and ($ask.code -eq 401) -and ($me.code -eq 401) -and $deployI012
Write-Log ("gates de Render: ready={0} identidad_fake={1} registro_sin_credencial={2} ask_sin_jwt={3} me_sin_jwt={4} codigo_I01.2={5}" -f $ready.code, $authFake, $reg.code, $ask.code, $me.code, $deployI012) $(if ($gatesOk) { 'PASS' } else { 'FAIL' })
if (-not $deployI012) { Stop-U2 'el relay no sirve el codigo de I01.2 (sin /me ni /assets por relay): despliega el main con I01.2' }
if (-not $gatesOk) { Stop-U2 'gates de Render no superados: revisa las variables (identidad real, relay activo, hash) y que el despliegue este Live' }

# ------------------------------------------------------------------ 5. PC1 solo servidor: sin navegador ni Claude, RAM suficiente
$waitEnd = (Get-Date).AddMinutes(10); $announced = $false
while ($true) {
    # Un proceso ya terminado que sigue listado (zombi: 0 hilos, sin ruta) no cuenta: no usa RAM ni red (I01.3-S01).
    $open = @(Get-Process -Name ($Browsers + @('claude', 'Claude')) -ErrorAction SilentlyContinue | Where-Object { $_.Threads.Count -gt 0 } | ForEach-Object { $_.ProcessName } | Sort-Object -Unique)
    $free = Get-AvailMB
    if ($open.Count -eq 0 -and $free -gt ($StartMB + $ApiOverheadMB)) { break }
    if (-not $announced) { Write-Log "esperando: cierra $(if ($open.Count) { $open -join ', ' } else { 'aplicaciones' }) (RAM $free MB; hacen falta mas de $($StartMB + $ApiOverheadMB))" 'WARN'; $announced = $true }
    if ((Get-Date) -gt $waitEnd) { Stop-U2 "PC1 no quedo como servidor: abiertos=$($open -join ',') RAM=$free MB" }
    Start-Sleep -Seconds 5
}
Write-Log "PC1 solo servidor: sin navegador ni Claude; RAM $(Get-AvailMB) MB" 'PASS'

# ------------------------------------------------------------------ 6..9: ventana funcional. Todo final pasa por el veredicto.
try {
    # 6. Modo ELSA semantico + agente; el token solo por entorno
    $agentLog = Join-Path $env:LOCALAPPDATA 'ELSA\mode\logs\agent.log'
    # rotate_logs() mueve el log anterior a agent.prev.log y el nuevo se abre en 'wb': el log actual es solo de esta
    # ejecucion. Se lee entero y cada linea se valida por fecha, evento y node_id (no por posicion).
    $modeArg = '-Semantic'; $llmReady = $true; $ramStop = $null
    if ($Generative) {
        # 6 a. Phi ANTES que ELSA (Start-ElsaMode -Generative lo exige), con el perfil de R1.D. Solo este proceso y sus
        # hijos: el .env no cambia. Umbral de carga de un modelo sin cambios: mas de 5120 MB libres.
        $modeArg = '-Generative'; $llmReady = $false
        $env:ELSA_LLM_BACKEND = 'llama_cpp'; $env:ELSA_LLM_BASE_URL = 'http://127.0.0.1:8080'; $env:ELSA_LLM_MODEL = 'phi-4-mini-instruct'
        $env:ELSA_LLM_CONTEXT_TOKENS = [string]$LlmContextTokens; $env:ELSA_LLM_MAX_OUTPUT_TOKENS = '512'; $env:ELSA_LLM_TEMPERATURE = '0'
        $env:ELSA_LLM_CONCURRENCY = '1'; $env:ELSA_LLM_TIMEOUT_SECONDS = '120'; $env:ELSA_LLM_HEALTH_TIMEOUT_SECONDS = '5'
        $env:ELSA_LLM_MODEL_PATH = $LlmModelPath; $env:ELSA_LLAMA_SERVER_PATH = $LlamaServerPath
        $freeNow = Get-AvailMB
        if ($freeNow -le $StartMB) { Write-Log "RAM $freeNow MB <= $StartMB MB: no se carga Phi" 'FAIL' }
        else {
            try {
                $Script:LlmStarted = $true   # desde que se intenta: la detencion se verifica igualmente
                Push-Location $Repo
                try { & (Join-Path $Repo 'scripts\Start-ElsaLlm.ps1') | Out-Null } finally { Pop-Location }
                $props = Invoke-RestMethod -Uri 'http://127.0.0.1:8080/props' -TimeoutSec 10; $nctx = 0
                if ($props.PSObject.Properties.Name -contains 'default_generation_settings' -and $props.default_generation_settings.PSObject.Properties.Name -contains 'n_ctx') { $nctx = [int]$props.default_generation_settings.n_ctx }
                elseif ($props.PSObject.Properties.Name -contains 'n_ctx') { $nctx = [int]$props.n_ctx }
                if ($nctx -ne $LlmContextTokens) { throw "llama-server n_ctx=$nctx distinto de $LlmContextTokens" }
                $freeNow = Get-AvailMB
                if ($freeNow -lt $StopMB) { $ramStop = $freeNow }
                else { $llmReady = $true; Write-Log "Phi listo (n_ctx=$nctx); RAM $freeNow MB" 'PASS' }
            } catch { Write-Log "Phi no arranco: $($_.Exception.Message)" 'FAIL' }
        }
        $Summary.llm_started = $llmReady
    }
    $modeStartUtc = [DateTime]::UtcNow
    if ($llmReady -and $null -eq $ramStop) {
        $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Script:NodeToken)
        try { $env:ELSA_AGENT_NODE_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
        try {
            $mode = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Repo 'scripts\Start-ElsaMode.ps1'), $modeArg) -WorkingDirectory $Repo -PassThru
            $Script:NodeStarted = $true
        } finally { Remove-Item Env:ELSA_AGENT_NODE_TOKEN -ErrorAction SilentlyContinue }
        Write-Log "Modo ELSA ($modeArg) lanzado en su ventana (PID $($mode.Id)); token retirado de este proceso" 'PASS'
    }
    $Script:NodeToken.Dispose(); $Script:NodeToken = $null
    $up = $false; $upEnd = (Get-Date).AddSeconds(300)
    while ($Script:NodeStarted -and -not $up -and (Get-Date) -lt $upEnd) {
        Start-Sleep -Seconds 5
        $freeNow = Get-AvailMB
        if ($freeNow -lt $StopMB) { $ramStop = $freeNow; break }
        try { $up = (Invoke-WebRequest 'http://127.0.0.1:8000/api/v1/health/live' -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { }
    }
    $Summary.startup_ok = $up
    if ($null -ne $ramStop) { $Summary.ram_stop = $true; $Summary.ram_min_mb = $ramStop; Write-Log "RAM $ramStop MB < $StopMB MB durante el arranque" 'FAIL' }
    elseif (-not $llmReady) { Write-Log 'Phi no quedo listo: ELSA no se arranca' 'FAIL' }
    elseif (-not $up) { Write-Log 'ELSA local no arranco en 300 s' 'FAIL' }
    else { Write-Log "ELSA local viva; RAM $(Get-AvailMB) MB" 'PASS' }

    # 6 bis. Registro EFECTIVO del nodo (hallazgo 4): evento node_registered escrito en agent.log tras el arranque.
    if ($up -and -not $Summary.ram_stop) {
        $regEnd = (Get-Date).AddSeconds(90); $registered = $false
        while (-not $registered -and (Get-Date) -lt $regEnd) {
            # La vigilancia de RAM sigue durante la espera del registro.
            $freeNow = Get-AvailMB
            if ($freeNow -lt $StopMB) { $Summary.ram_stop = $true; $Summary.ram_min_mb = $freeNow; Write-Log "RAM $freeNow MB < $StopMB MB esperando el registro del nodo" 'FAIL'; break }
            $registered = Test-NodeRegistered $agentLog $NodeId $modeStartUtc
            if (-not $registered) { Start-Sleep -Seconds 3 }
        }        $Summary.node_registered_ok = $registered
        Write-Log "registro del nodo $NodeId en el relay (agent.log, node_registered): $registered" $(if ($registered) { 'PASS' } else { 'FAIL' })
    }

    # 7. Validacion desde el OTRO computador, con vigilancia de RAM (el aviso se muestra UNA vez)
    if ($up -and -not $Summary.ram_stop -and $Summary.node_registered_ok) {
        $csv = Join-Path $RunDir 'ram.csv'; 'time,available_mb' | Out-File $csv -Encoding utf8
        Write-Host ''
        Write-Host '== VALIDACION REMOTA (en el OTRO computador) ==' -ForegroundColor Yellow
        Write-Host "   1. Abre $RelayUrl/app/ e inicia sesion con el USUARIO DE PRUEBA (token: get-test-token.ps1 en ese computador)."
        Write-Host '   2. Comprueba primero que entra y ve su equipo; despues R-a..R-e. Aqui solo se vigila la RAM.'
        Write-Host "   3. Al terminar vuelve a PC1 y escribe FIN. Plazo: $WindowMinutes min. Si la RAM baja de $StopMB MB, se detiene el Modo ELSA."
        Write-Host -NoNewline '   FIN: '
        $winEnd = (Get-Date).AddMinutes($WindowMinutes); $minFree = Get-AvailMB; $nextCsv = Get-Date; $buf = ''; $interactive = -not [Console]::IsInputRedirected
        while ($true) {
            $free = Get-AvailMB; if ($free -lt $minFree) { $minFree = $free }
            if ((Get-Date) -ge $nextCsv) { '{0},{1}' -f (Get-Date -Format 'HH:mm:ss'), $free | Add-Content $csv -Encoding UTF8; $nextCsv = (Get-Date).AddSeconds(10) }
            if ($free -lt $StopMB) { Write-Host ''; $Summary.ram_stop = $true; Write-Log "RAM $free MB < $StopMB MB: se detiene el Modo ELSA" 'FAIL'; break }
            if ((Get-Date) -gt $winEnd) { Write-Host ''; Write-Log 'plazo de la ventana agotado' 'WARN'; break }
            if (-not $interactive) { $buf = [string](Read-Host); if ($buf.Trim().ToUpper() -eq 'FIN') { break } else { continue } }
            if ([Console]::KeyAvailable) {
                $key = [Console]::ReadKey($true)
                if ($key.Key -eq 'Enter') { Write-Host ''; if ($buf.Trim().ToUpper() -eq 'FIN') { break }; $buf = ''; Write-Host -NoNewline '   FIN: ' }
                elseif ($key.Key -eq 'Backspace') { if ($buf.Length -gt 0) { $buf = $buf.Substring(0, $buf.Length - 1); Write-Host -NoNewline "`b `b" } }
                elseif ([int]$key.KeyChar -ge 32) { $buf += $key.KeyChar; Write-Host -NoNewline $key.KeyChar }
            } else { Start-Sleep -Milliseconds 250 }
        }
        $Summary.ram_min_mb = $minFree
        Write-Log "RAM minima durante la ventana: $minFree MB" $(if ($Summary.ram_stop) { 'FAIL' } else { 'INFO' })
    }
} finally {
    # 8. Detencion SIEMPRE (tambien ante Ctrl+C o error), verificada
    Clear-Secrets
    if ($Script:NodeStarted) {
        $Summary.stopped_ok = Stop-ElsaNode
        Write-Log "Modo ELSA detenido: $($Summary.stopped_ok)" $(if ($Summary.stopped_ok) { 'PASS' } else { 'FAIL' })
    }
    if ($Script:LlmStarted) {
        # Phi detenido es parte de la detencion: si no queda detenido, la detencion falla (u2_verdict, stopped_ok).
        $Summary.llm_stopped_ok = Stop-ElsaPhi
        Write-Log "Phi detenido: $($Summary.llm_stopped_ok)" $(if ($Summary.llm_stopped_ok) { 'PASS' } else { 'FAIL' })
        if (-not $Summary.llm_stopped_ok) { $Summary.stopped_ok = $false }
        elseif ($null -eq $Summary.stopped_ok) { $Summary.stopped_ok = $true }
    }
    Save-Summary
}

# 9. Acceso remoto y comprobaciones funcionales (solo hallazgos pendientes + consulta completa)
$checkText = [ordered]@{
    'R-a' = 'Consulta completa por el relay "Cada cuanto se lubrica el rodamiento?": mensaje coherente, 3 pasajes y "Ver N pasajes mas", citas y canales'
    'R-b' = '"Que voltaje lleva el tablero de la prensa?": Sin evidencia, motivo otro tema'
    'R-c' = '"Buscar material: rodamiento": candidatos ANTES que el resto, sin seleccion, Posible baja como advertencia'
    'R-d' = '"Buscar material: cuatro rodamientos": mensaje de escribirlo sin cantidad'
    'R-e' = 'A 320 px y 1366 px: sin desplazamiento horizontal, la barra no tapa la respuesta, botones de 44 px o mas'
    'G-a' = 'Tampella, "Que rodamientos tiene la Tampella registrados en su BOM demostrativa?", "Cual es el codigo SAP del rodamiento de la polea de la Tampella?" y "Cuantas unidades tiene instaladas el rodamiento de la polea segun la BOM?": bloque "Respuesta redactada por el modelo" con citas; cada codigo y cantidad son los de SU componente (contrastar con el detalle privado)'
    'G-b' = 'Tampella, pregunta sin evidencia en la BOM: SIN bloque redactado por el modelo (nada inventado)'
    'G-c' = 'Tampella, "Tenemos existencias del material <codigo>?" y "En que centros y almacenes esta disponible el material <codigo>?": disponibilidad, centro y almacen de Materiales y SIN bloque redactado por el modelo'
}
$dependentReason = $null
if (-not $Summary.startup_ok -or -not $Summary.node_registered_ok) { $dependentReason = 'BLOQUEADO' }
elseif ($Summary.ram_stop) { $dependentReason = 'DETENIDO' }
else {
    Write-Host ''
    Write-Host '   [ACCESO] El USUARIO DE PRUEBA inicio sesion en el relay y vio su equipo (antes de R-a..R-e).'
    $a = Ask-Choice '   Resultado (s/n):' @('s', 'n') 15
    if ($a -eq 's') {
        $Summary.access_ok = $true; Write-Log 'acceso remoto: PASS' 'PASS'
        # Rechazo de una cuenta de Materiales SIN cuenta en ELSA (hallazgo 4). 'o' o plazo = sin evaluar.
        Write-Host '   [SIN-CUENTA] Con una cuenta de Materiales SIN cuenta en ELSA, el inicio de sesion remoto muestra'
        Write-Host '                "no tiene una cuenta activa en ELSA" y no da acceso.'
        $n = Ask-Choice '   Resultado (s/n/o):' @('s', 'n', 'o') 15
        $Summary.no_account_rejected_ok = $(if ($n -eq 's') { $true } elseif ($n -eq 'n') { $false } else { $null })
        Write-Log "usuario sin cuenta ELSA rechazado: $(if ($null -eq $Summary.no_account_rejected_ok) { 'SIN EVALUAR' } else { $Summary.no_account_rejected_ok })" $(if ($Summary.no_account_rejected_ok -eq $true) { 'PASS' } elseif ($Summary.no_account_rejected_ok -eq $false) { 'FAIL' } else { 'WARN' })
    }
    else {
        $Summary.access_ok = $(if ($a -eq 'n') { $false } else { $null })
        $rd = Read-Answer '   Mensaje mostrado o causa (sin datos personales ni secretos):' (Get-Date).AddMinutes(10)
        $Summary.access_detail = $(if ($rd.ContainsKey('text')) { ([string]$rd.text).Trim() } else { $null })
        Write-Log "acceso remoto: NO ($($Summary.access_detail)); se omiten las comprobaciones dependientes" 'FAIL'
        $dependentReason = 'BLOQUEADO'
    }
}
foreach ($id in $RequiredChecks) {
    if ($dependentReason) { $Summary.checks += [ordered]@{ id = $id; result = $dependentReason; detail = '' }; continue }
    Write-Host ''; Write-Host ("   [{0}] {1}" -f $id, $checkText[$id])
    $a = Ask-Choice '   Resultado (s/n/o):' @('s', 'n', 'o') 15
    $res = $(switch ($a) { 's' { 'PASS' } 'n' { 'FAIL' } default { 'OMITIDO' } })
    $note = ''; if ($res -eq 'FAIL') { $rd = Read-Answer '   Que se observo (sin datos personales ni secretos):' (Get-Date).AddMinutes(10); if ($rd.ContainsKey('text')) { $note = ([string]$rd.text).Trim() } }
    $Summary.checks += [ordered]@{ id = $id; result = $res; detail = $note }
    # El bloque redactado solo aparece si la API marco is_generated=true tras verificar citas y cifras (ADR 0043).
    if ($id -eq 'G-a') { $Summary.generation_validated = $(if ($res -eq 'PASS') { $true } elseif ($res -eq 'FAIL') { $false } else { $null }) }
    Write-Log "${id}: $res $note" $(if ($res -eq 'PASS') { 'PASS' } elseif ($res -eq 'FAIL') { 'FAIL' } else { 'WARN' })
}

# 10. Restauracion de la configuracion segura y verificacion publica (nunca queda oculta)
Show-Restore
$until = (Get-Date).AddMinutes(20); $ans = ''
while ($ans -ne 'RESTAURADO') {
    $rd = Read-Answer '   Escribe RESTAURADO cuando el despliegue de Render con la configuracion segura este Live:' $until
    if ($rd.ContainsKey('stop')) { break }
    $ans = ([string]$rd.text).Trim().ToUpper()
}
$ready = Invoke-Status 'GET' "$RelayUrl/api/v1/health/ready"
$reg = Invoke-Status 'POST' "$RelayUrl/api/v1/relay/node/register" '{}'
$fakeBack = $ready.text -match '"auth":\{[^}]*fake'
# Hallazgo 1: solo un 404 exacto acredita que la ruta del nodo ya no existe. Un 500 o un fallo de conexion (-1), no.
# La decision final la toma u2_verdict.restoration_ok a partir de estos valores observados.
$Summary.restoration_ok = ($ready.code -eq 200) -and $fakeBack -and ($reg.code -eq 404)
$Summary.restore = [ordered]@{ ready = $ready.code; auth_fake = [bool]$fakeBack; register = $reg.code }
Write-Log ("restauracion: ready={0} identidad_fake={1} registro={2} (se exige 404)" -f $ready.code, $fakeBack, $reg.code) $(if ($Summary.restoration_ok) { 'PASS' } else { 'FAIL' })

Complete-U2
} finally {
    # Plazo vencido, Ctrl+C o error inesperado despues de pedir el cambio en Render: nunca sin instrucciones.
    if ($Script:RenderTouched -and $null -eq $Summary.restore) {
        # Evidencia: la ventana termino sin verificar la restauracion (plazo, Ctrl+C, error o gates fallidos).
        $Summary.restore_pending = $true
        try { Save-Summary } catch { }
    }
    if ($Script:RenderTouched -and -not $Script:RestoreShown) {
        Write-Host ''
        Write-Host '   La ventana termino antes de verificar la restauracion: restaura Render ahora.' -ForegroundColor Red
        Show-Restore
    }
}
