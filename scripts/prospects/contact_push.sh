#!/bin/bash
# Copy the contact search results to the server, rehearse on a copy of the live database, then apply for real.
# Safe to run again and again: only blank fields are filled.
set -e
T="C:/Users/mtkal/AppData/Local/Temp"

# Keep the second pass going: start it if it is not running and not finished; if it has written nothing for
# 40 minutes it froze (as the first pass once did), so stop it and start again. It resumes where it left off.
if [ -f "$T/ct_pass2.json" ]; then
  left=$(node -e "
const fs=require('fs');const all=JSON.parse(fs.readFileSync('$T/ct_pass2.json','utf8')).map(x=>x.id);
const p='$T/ct_results2.jsonl';const done=new Set(fs.existsSync(p)?fs.readFileSync(p,'utf8').split('\n').filter(Boolean).map(l=>{try{return JSON.parse(l).id}catch{return null}}):[]);
console.log(all.filter(i=>!done.has(i)).length)")
  pid=$(powershell -NoProfile -Command "(Get-CimInstance Win32_Process | Where-Object { \$_.Name -eq 'node.exe' -and \$_.CommandLine -match 'ct_pass2' }).ProcessId" | tr -d '\r' | head -1)
  if grep -q "ENGINE brave refused" "$T/ct_run2.log" 2>/dev/null; then
    echo "second pass: Brave refused the key or credit ran out; not restarting"
  elif [ "$left" -gt 0 ]; then
    stale=0
    [ -n "$pid" ] && [ -f "$T/ct_results2.jsonl" ] && [ $(( $(date +%s) - $(stat -c %Y "$T/ct_results2.jsonl") )) -gt 2400 ] && stale=1
    if [ -z "$pid" ] || [ "$stale" = 1 ]; then
      [ -n "$pid" ] && taskkill.exe /F /T /PID "$pid" >/dev/null 2>&1 && echo "second pass froze: restarted"
      powershell -NoProfile -Command "Start-Process cmd.exe -ArgumentList '/c','C:\Users\mtkal\AppData\Local\Temp\ct_pass2.bat' -WindowStyle Hidden"
      echo "second pass started ($left clubs left)"
    fi
  fi
fi
cat "$T/ct_results.jsonl" $( [ -f "$T/ct_results2.jsonl" ] && echo "$T/ct_results2.jsonl" ) > "$T/ct_results_snap.jsonl"   # first pass, then the second
scp -q "$T/ct_results_snap.jsonl" "$T/ct_apply.py" k6-server:/tmp/
ssh -o BatchMode=yes -o ConnectTimeout=20 k6-server '
set -e
podman cp /tmp/ct_results_snap.jsonl offdays_app_1:/tmp/ct_results.jsonl
podman cp /tmp/ct_apply.py offdays_app_1:/tmp/ct_apply.py
rm -f /tmp/ct_results_snap.jsonl /tmp/ct_apply.py
podman exec offdays_app_1 python -c "
import sqlite3; from offdays.config import CONFIG
s = sqlite3.connect(f\"file:{CONFIG.db_path}?mode=ro\", uri=True); d = sqlite3.connect(\"/tmp/ct_copy.db\"); s.backup(d); d.close()"
echo REHEARSAL
podman exec offdays_app_1 python -c "import runpy, sys; sys.argv = [\"x\", \"/tmp/ct_results.jsonl\", \"/tmp/ct_copy.db\"]; runpy.run_path(\"/tmp/ct_apply.py\", run_name=\"__main__\")"
echo LIVE
podman exec offdays_app_1 python -c "import runpy, sys; sys.argv = [\"x\", \"/tmp/ct_results.jsonl\"]; runpy.run_path(\"/tmp/ct_apply.py\", run_name=\"__main__\")"
podman exec offdays_app_1 rm -f /tmp/ct_copy.db /tmp/ct_results.jsonl /tmp/ct_apply.py
'
echo "first pass: $(wc -l < "$T/ct_results.jsonl") | second pass: $(cat "$T/ct_results2.jsonl" 2>/dev/null | wc -l) of $(grep -o '"id"' "$T/ct_pass2.json" 2>/dev/null | wc -l)"
