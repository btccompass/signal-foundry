# Uses the double-click files on a real Windows machine, with pretend money and MEXC's live prices.
$ErrorActionPreference = "Stop"
function Need($text, $file) { if (-not (Select-String -Path $file -Pattern $text -Quiet)) { Get-Content $file; throw "missing: $text" } }
$d = "$env:TEMP\My Bots\deltron"; New-Item -ItemType Directory -Force $d | Out-Null; Copy-Item mexc\windows\*.bat, mexc\mexc_bot.py $d
Set-Location $d
"pretend`n1000`nno`npart`n`n" | cmd /c 1-setup.bat > a.txt; Need "runs with pretend money" a.txt; Need "part of the day" settings.json
# left running: the first check works, it is killed the hard way, and it goes on
$p = Start-Process python -ArgumentList "-u", "mexc_bot.py", "loop" -RedirectStandardOutput b.txt -RedirectStandardError be.txt -PassThru -NoNewWindow; Start-Sleep 60
Stop-Process -Id $p.Id -Force; Get-Content b.txt; Need "Pretend account" b.txt; if (Select-String -Path b.txt -Pattern "unexpected" -Quiet) { throw "error in the loop" }
"`n" | cmd /c 3-status.bat > c.txt; Need "Position 0 contracts" c.txt
Remove-Item running.lock -ErrorAction SilentlyContinue
"`n" | cmd /c 4-rehearse.bat > e.txt; Get-Content e.txt; Need "The rehearsal went right" e.txt; if ((Select-String -Path e.txt -Pattern "RIGHT").Count -ne 7) { throw "not all steps" }
"`n" | cmd /c 5-start-with-windows.bat > f.txt; Need "Done" f.txt
$l = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\Deltron Swing.bat"; Get-Content $l; Need "2-start.bat" $l; Remove-Item b2.txt -ErrorAction SilentlyContinue
$q = Start-Process cmd -ArgumentList "/c", "`"$l`"" -PassThru; Start-Sleep 45; if (-not (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*mexc_bot.py*loop*" })) { throw "it did not start from the start-up folder" }
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*mexc_bot.py*loop*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
"`n" | cmd /c 6-stop-starting-with-windows.bat > g.txt; if (Test-Path $l) { throw "still starts by itself" }
"ALL RIGHT ON WINDOWS"
