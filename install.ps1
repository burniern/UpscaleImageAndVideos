# Installation du Publieur Instagram & Facebook, en une commande (Windows 10 / 11).
#
#   Touche Windows + R, coller la ligne suivante, puis Entree :
#   powershell -ExecutionPolicy Bypass -NoProfile -Command "irm https://raw.githubusercontent.com/burniern/UpscaleImageAndVideos/main/install.ps1 | iex"
#
# Ce script :
#   1. telecharge l'application dans %LOCALAPPDATA%\PublieurSocial (aucun droit administrateur) ;
#   2. y installe une copie privee de Python (rien n'est installe dans Windows) ;
#   3. cree un raccourci sur le Bureau, puis lance l'application.
# Relancer la commande repare ou met a jour l'installation (les donnees sont conservees).

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo      = 'burniern/UpscaleImageAndVideos'
$Branch    = if ($env:PUBLIEUR_BRANCHE) { $env:PUBLIEUR_BRANCHE } else { 'main' }  # branche de test possible
$PyVersion = '3.12.8'
$Dest      = Join-Path $env:LOCALAPPDATA 'PublieurSocial'
$App       = Join-Path $Dest 'social-publisher'
$Py        = Join-Path $Dest 'python'
$ZipUrl    = "https://codeload.github.com/$Repo/zip/refs/heads/$Branch"
$Tmp       = Join-Path $env:TEMP ("publieur-" + [guid]::NewGuid().ToString('N'))

function Step($n, $text) { Write-Host ""; Write-Host "[$n/4] $text" -ForegroundColor Cyan }

try {
    Write-Host "=== Installation du Publieur Instagram & Facebook ===" -ForegroundColor Green
    if (-not [Environment]::Is64BitOperatingSystem) { throw "Windows 64 bits est necessaire." }
    New-Item -ItemType Directory -Force -Path $Dest, $App, $Tmp | Out-Null

    # 1. Application
    Step 1 "Telechargement de l'application..."
    Invoke-WebRequest $ZipUrl -OutFile "$Tmp\code.zip" -UseBasicParsing
    Expand-Archive "$Tmp\code.zip" "$Tmp\code" -Force
    $src = Get-ChildItem "$Tmp\code" -Directory | Select-Object -First 1
    $srcApp = Join-Path $src.FullName 'social-publisher'
    if (-not (Test-Path $srcApp)) {
        throw "L'application n'est pas encore publiee sur la branche '$Branch' du depot (pull request pas encore fusionnee ?)."
    }
    foreach ($d in 'app', 'config') {
        if (Test-Path "$App\$d") { Remove-Item "$App\$d" -Recurse -Force }
    }
    Copy-Item "$srcApp\*" $App -Recurse -Force
    Set-Content -Path "$App\.installation" -Value $ZipUrl -Encoding ASCII

    # 2. Python prive
    Step 2 "Installation de Python (copie privee, environ 1 minute)..."
    if (-not (Test-Path "$Py\python.exe")) {
        Invoke-WebRequest "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-amd64.zip" -OutFile "$Tmp\python.zip" -UseBasicParsing
        Expand-Archive "$Tmp\python.zip" $Py -Force
        $pth = Get-ChildItem $Py -Filter 'python*._pth' | Select-Object -First 1
        (Get-Content $pth.FullName) -replace '^#\s*import site', 'import site' | Set-Content $pth.FullName -Encoding ASCII
        Invoke-WebRequest 'https://bootstrap.pypa.io/get-pip.py' -OutFile "$Tmp\get-pip.py" -UseBasicParsing
        & "$Py\python.exe" "$Tmp\get-pip.py" --no-warn-script-location -q
        if ($LASTEXITCODE -ne 0) { throw "Installation de pip impossible." }
    }

    # 3. Composants Python
    Step 3 "Installation des composants (quelques minutes)..."
    & "$Py\python.exe" -m pip install --upgrade --no-warn-script-location -q --disable-pip-version-check -r "$App\requirements.txt"
    if ($LASTEXITCODE -ne 0) { throw "Installation des composants impossible (connexion internet ?)." }

    # 4. Raccourci sur le Bureau
    Step 4 "Creation du raccourci sur le Bureau..."
    $desktop = [Environment]::GetFolderPath('Desktop')
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut((Join-Path $desktop 'Publieur Instagram Facebook.lnk'))
    $lnk.TargetPath = "$Py\python.exe"
    $lnk.Arguments = '"' + "$App\run.py" + '"'
    $lnk.WorkingDirectory = $App
    $lnk.Description = 'Publier sur Instagram et Facebook'
    $lnk.IconLocation = "$env:SystemRoot\System32\imageres.dll,108"
    $lnk.Save()

    Write-Host ""
    Write-Host "Installation terminee !" -ForegroundColor Green
    Write-Host "Utilisez desormais le raccourci 'Publieur Instagram Facebook' sur le Bureau."
    Write-Host "Premier lancement : l'application telecharge encore ses outils video et IA (quelques minutes)."
    Write-Host "Ensuite, entrez le mot de passe de l'evenement qu'on vous a donne."
    Start-Process -FilePath "$Py\python.exe" -ArgumentList ('"' + "$App\run.py" + '"') -WorkingDirectory $App
}
catch {
    Write-Host ""
    Write-Host "L'installation a echoue : $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Verifiez la connexion internet puis relancez la meme commande."
}
finally {
    Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Host ""
Read-Host "Appuyez sur Entree pour fermer cette fenetre"
