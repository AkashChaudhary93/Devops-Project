#!/usr/bin/env bash
# Local pre-deployment validation — mirrors .github/workflows/validate.yml
# Usage: cd local-simulation && ./validate.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"

echo "==> Puppet manifest syntax"
MANIFESTS=$(find "$ROOT/puppet/modules" -name '*.pp' -type f | sed "s|$ROOT/||" | tr '\n' ' ')
docker run --rm --entrypoint /opt/puppetlabs/bin/puppet \
  -v "$ROOT:/work" -w /work akash/puppet-agent:8 \
  parser validate puppet/manifests/site.pp $MANIFESTS

echo "==> ERB template syntax"
ruby -rerb -e '
  Dir.glob(File.join(ARGV[0], "puppet/modules/**/*.erb")).each do |f|
    RubyVM::InstructionSequence.compile(ERB.new(File.read(f)).src)
    puts "  OK  #{File.basename(f)}"
  end
' "$ROOT"

echo "==> Docker Compose configuration"
docker compose -f "$ROOT/local-simulation/docker-compose.yml" config --quiet
echo "  OK  docker-compose.yml"

echo "All checks passed — safe to deploy."
