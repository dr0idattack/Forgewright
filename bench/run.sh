#!/bin/bash
# usage: run.sh <model> <task>
B=$(cd "$(dirname "$0")" && pwd); m=$1; t=$2; n=$(echo $m | sed 's#.*/##'); mkdir -p $B/out $B/bin $B/work
flags=""; [ $t = actor ] && flags="-swift-version 6"
s=$(date +%s)
(cd $B/work && timeout 420 ~/.opencode/bin/opencode run -m "$m" "$(cat $B/p_$t.txt)" > $B/out/$n.$t.txt 2>&1)
d=$(( $(date +%s)-s ))
python3 -I -c "
import re,sys; src=open(sys.argv[1]).read(); m=re.findall(r'\`\`\`(?:swift)?\n(.*?)\`\`\`', src, re.S); open(sys.argv[2],'w').write((m[-1] if m else src))" $B/out/$n.$t.txt $B/bin/$n.$t.swift
if timeout 180 swiftc -O $flags -o $B/bin/$n.$t $B/bin/$n.$t.swift $B/$t/main.swift 2>$B/bin/$n.$t.err; then
  r=$(timeout 60 $B/bin/$n.$t 2>&1 | grep SCORE || echo "SCORE 0/5 (crash/timeout)")
else r="COMPILE FAIL: $(grep -m1 error: $B/bin/$n.$t.err | sed 's#.*/##' | cut -c1-110)"; fi
echo "$n $t ${d}s $r"
sc=$(echo "$r" | grep -o '[0-9]/5' | head -1); [ -z "$sc" ] && { [ $d -ge 420 ] && sc="no answer" || sc="compile fail"; }
printf '{"time":"%s","model":"%s","task":"%s","secs":%d,"score":"%s"}\n' "$(date +%m-%d\ %H:%M)" "${n%-free}" "$t" "$d" "$sc" >> ~/.cyrus/factory/bench.jsonl
