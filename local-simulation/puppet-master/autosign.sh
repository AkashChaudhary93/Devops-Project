#!/bin/sh
# Puppet Server autosign policy (INT333 capstone).
# Puppet pipes the full CSR (PEM) into this script on stdin.
# Exit 0 signs the request; exit 1 leaves it pending for manual review.
csr=$(cat)
subject=$(printf '%s\n' "$csr" | openssl req -noout -subject 2>/dev/null)
certname=$(printf '%s' "$subject" | sed -n 's/.*CN[[:space:]]*=[[:space:]]*\([^,]*\).*/\1/p')
case "$certname" in
  agent1.devops.local|agent2.devops.local) exit 0 ;;
  *) exit 1 ;;
esac
