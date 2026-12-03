<#
.SYNOPSIS
    Inicia el Modo ELSA en este equipo: ELSA local y el agente de PC1, en orden.

.DESCRIPTION
    Ejecuta `python -m elsa.pc1 start` con el Python del .venv del repositorio.
    La ventana queda abierta mientras el Modo ELSA está en marcha: es la
    ventana «Modo ELSA». Para detenerlo, Ctrl+C en ella o Stop-ElsaMode.ps1.

    Antes de arrancar se comprueba la configuración. Si el token del nodo no
    está en el entorno de esta sesión, se pide sin mostrarlo en pantalla. El
    token nunca se pasa como parámetro ni se escribe en un archivo.

    No requiere administrador y no cambia nada permanente de Windows: no
    instala servicios, no toca el registro ni el cortafuegos y no abre puertos.
    Ver docs/pc1-modo-elsa-runbook.md.

.PARAMETER Semantic
    Perfil semántico de assistant.ask (A05.1): activa el canal BGE-M3 **solo en esta
    sesión** (no toca el .env ni la configuración global, que lo deja apagado). La API
    carga el modelo una vez al arrancar si la RAM disponible supera
    ELSA_ASSISTANT_SEMANTIC_MIN_FREE_MB (5120 por defecto); si no, arranca con búsqueda
    exacta + léxica y lo declara. Se niega si llama-server (Phi) está en marcha: en PC1
    los dos modelos no conviven (A05.0). El arranque tarda 45-65 s más.

.PARAMETER Generative
    Perfil generativo de assistant.ask (A05.2 minimo, I01.3): Phi redacta sobre la BOM publicada, verificado,
    sin BGE-M3. Exige llama-server en marcha (scripts\Start-ElsaLlm.ps1) y es incompatible con -Semantic.
    Solo en esta sesion; no toca el .env.

.EXAMPLE
    .\scripts\Start-ElsaMode.ps1
    .\scripts\Start-ElsaMode.ps1 -Semantic
#>

[CmdletBinding()]
param(
    [switch] $Semantic,
    [switch] $Generative
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# El Python del entorno del repositorio, sin `uv run`: operar el nodo no debe
# sincronizar dependencias ni tocar la red.
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    Write-Host 'No se encontró el entorno de ELSA (.venv). Prepárelo siguiendo el README.' -ForegroundColor Red
    exit 2
}

if ($Semantic) {
    if (Get-Process -Name 'llama-server' -ErrorAction SilentlyContinue) {
        Write-Host 'llama-server (Phi) está en marcha: BGE-M3 y Phi no conviven en PC1. Deténgalo antes.' -ForegroundColor Red
        exit 2
    }
    # Solo este proceso y sus hijos: el supervisor copia el entorno a la API.
    $env:ELSA_ASSISTANT_SEMANTIC_ENABLED = 'true'
    $env:ELSA_EMBEDDINGS_MODEL_ID = 'BAAI/bge-m3'
    $env:ELSA_EMBEDDINGS_REVISION = '5617a9f61b028005a4858fdac845db406aefb181'
    $env:ELSA_EMBEDDINGS_DIMENSION = '1024'
    $env:ELSA_EMBEDDINGS_DEVICE = 'cpu'
    $env:ELSA_EMBEDDINGS_BATCH_SIZE = '4'
    # Sin red hacia HuggingFace y sin conversión de pesos (docs/embeddings-operations.md).
    $env:HF_HUB_OFFLINE = '1'
    $env:DISABLE_SAFETENSORS_CONVERSION = '1'
    Write-Host 'Perfil semántico aplicado a esta sesión (BGE-M3 se carga al arrancar si hay RAM).' -ForegroundColor Cyan
}

if ($Generative) {
    # A05.2 minimo (I01.3, ADR 0043): Phi redacta sobre la BOM publicada. Phi sin BGE-M3.
    if ($Semantic) {
        Write-Host '-Generative y -Semantic son incompatibles: Phi y BGE-M3 no conviven en PC1.' -ForegroundColor Red
        exit 2
    }
    if (-not (Get-Process -Name 'llama-server' -ErrorAction SilentlyContinue)) {
        Write-Host 'llama-server (Phi) no esta en marcha. Arranquelo antes con scripts\Start-ElsaLlm.ps1.' -ForegroundColor Red
        exit 2
    }
    # Solo este proceso y sus hijos; el .env no cambia.
    $env:ELSA_LLM_BACKEND = 'llama_cpp'
    $env:ELSA_ASSISTANT_GENERATIVE_ENABLED = 'true'
    $env:ELSA_ASSISTANT_SEMANTIC_ENABLED = 'false'
    Write-Host 'Perfil generativo aplicado a esta sesion (Phi sobre la BOM publicada, sin BGE-M3).' -ForegroundColor Cyan
}

# Nombre de la ventana para el operador; algunos hosts no lo permiten.
try { $Host.UI.RawUI.WindowTitle = 'Modo ELSA' } catch { }

# ELSA y el agente leen el .env de la raíz del repositorio: se ejecuta desde ahí.
Push-Location -LiteralPath $RepoRoot
try {
    & $Python -m elsa.pc1 start
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code
