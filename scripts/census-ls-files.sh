#!/usr/bin/env bash
# Census: count git ls-files calls per publish-CLI process during one case.
# Usage: census.sh <case>   (run from repo root). Prints: total, lsfiles, per-publish max/sum.
set -u
d=$(mktemp -d)
real_git=$(command -v git)
cat > "$d/git" <<SHIM
#!/bin/bash
p=\$(ps -o command= -p \$PPID 2>/dev/null)
case "\$p" in *run-artifact-integrity.py\ publish*) tag="P\$PPID";; *) tag=O;; esac
printf '%s\t%s\n' "\$tag" "\${1-}" >> "$d/log"
exec "$real_git" "\$@"
SHIM
chmod +x "$d/git"; : > "$d/log"
PATH="$d:$PATH" bash scripts/test-run-artifact-integrity.sh "$1" | tail -1
awk -F'\t' '{t++} $2=="ls-files"{l++} $1 ~ /^P/ && $2=="ls-files"{c[$1]++}
END{m=0;s=0;n=0;for(k in c){n++;s+=c[k];if(c[k]>m)m=c[k]}
printf "total=%d lsfiles=%d publish_procs_with_lsfiles=%d publish_lsfiles_sum=%d publish_lsfiles_max=%d\n",t,l,n,s,m}' "$d/log"
rm -rf "$d"
