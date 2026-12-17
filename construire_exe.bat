@echo off
rem Construit le programme Windows (VeilleTelegram.exe). A lancer une seule fois, sur un PC Windows.
setlocal
cd /d "%~dp0"
echo.
echo === Construction de Veille Telegram pour Windows ===
echo.

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
%PY% --version
if errorlevel 1 (
    echo.
    echo Python est introuvable. Installez-le depuis https://www.python.org/downloads/
    echo en cochant "Add python.exe to PATH", puis relancez ce fichier.
    pause
    exit /b 1
)

if not exist ".venv_build\Scripts\python.exe" (
    echo Creation de l'environnement de construction...
    %PY% -m venv .venv_build
    if errorlevel 1 goto :erreur
)
call ".venv_build\Scripts\activate.bat"

echo Installation des composants, cela peut prendre quelques minutes...
python -m pip install --upgrade pip
if errorlevel 1 goto :erreur
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :erreur

echo Verification des tests du noyau...
python tests\test_core.py
if errorlevel 1 echo AVERTISSEMENT: un test du noyau a signale un probleme. La construction continue.
python tests\test_collector.py
if errorlevel 1 echo AVERTISSEMENT: un test du collecteur a signale un probleme. La construction continue.

echo Construction du programme...
python -m PyInstaller --noconfirm --clean veille_telegram.spec
if errorlevel 1 goto :erreur

copy /Y GUIDE_UTILISATEUR.txt "dist\VeilleTelegram\GUIDE_UTILISATEUR.txt" >nul

echo Verification du programme...
start /wait "" "dist\VeilleTelegram\VeilleTelegram.exe" --autotest
if errorlevel 1 goto :erreur

echo Creation de l'archive a distribuer...
if exist VeilleTelegram_windows.zip del VeilleTelegram_windows.zip
powershell -NoProfile -Command "Compress-Archive -Path 'dist\VeilleTelegram' -DestinationPath 'VeilleTelegram_windows.zip'"
if errorlevel 1 goto :erreur

set "AVERT="
for /r %%f in (*.session) do set "AVERT=1"
for /r %%f in (veille.db) do if exist "%%f" set "AVERT=1"
if defined AVERT (
    echo.
    echo ATTENTION: des fichiers sensibles ^(session Telegram ou donnees d'enquete^) sont presents
    echo dans le dossier du projet. Ne distribuez QUE VeilleTelegram_windows.zip, jamais ce dossier.
)
echo.
echo === TERMINE ===
echo Programme : dist\VeilleTelegram\VeilleTelegram.exe
echo A distribuer : VeilleTelegram_windows.zip  (a decompresser puis lancer VeilleTelegram.exe)
echo.
pause
exit /b 0

:erreur
echo.
echo *** ECHEC de la construction. Copiez les messages ci-dessus pour obtenir de l'aide. ***
pause
exit /b 1
