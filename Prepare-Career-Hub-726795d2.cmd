@echo off
setlocal
title Career Hub - Prepare GitHub upload
cd /d "D:\project\agents\career-hub" || goto failed
if not exist ".git\HEAD" goto failed
set "log=.git\career-hub-export-726795d2.log"
call :prepare > "%log%" 2>&1
if errorlevel 1 goto issue
type "%log%"
echo Done. Return to Devin to review and upload the bundle.
pause
exit /b 0

:prepare
where git.exe >nul 2>&1
if errorlevel 1 set "PATH=%PATH%;%ProgramFiles%\Git\cmd;%LocalAppData%\Programs\Git\cmd"
git --version || exit /b 1
git symbolic-ref --short HEAD | findstr /x "master" || exit /b 1
git status --short --branch || exit /b 1
echo Building web interface...
call npm.cmd --prefix web run build > "web\career-hub-build-726795d2.local" 2>&1
if errorlevel 1 goto buildIssue
type "web\career-hub-build-726795d2.local"
echo Preparing the project source commit...
set "sources=.gitignore README.md requirements.txt run.py career_hub/*.py tests/*.py web/index.html web/package.json web/package-lock.json web/vite.config.ts web/tsconfig.json web/src/*.ts web/src/*.css web/src/*.vue"
git add -- %sources% || exit /b 1
git diff --cached --quiet -- %sources%
if errorlevel 2 exit /b 1
if not errorlevel 1 goto bundle
git commit --only -m "Prepare Career Hub for GitHub with the redesigned dashboard and local data exclusions" -- %sources% || exit /b 1

:bundle
git bundle create ".git\career-hub-726795d2.bundle" refs/heads/master || exit /b 1
git bundle verify ".git\career-hub-726795d2.bundle" || exit /b 1
git status --short --branch
exit /b 0

:buildIssue
type "web\career-hub-build-726795d2.local"
exit /b 1

:issue
type "%log%"
:failed
echo Preparation failed. Return to Devin to check the log.
pause
exit /b 1
