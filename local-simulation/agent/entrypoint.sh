#!/bin/bash
# Puppet-managed node bootstrap for the INT333 local simulation.
set -u

mkdir -p /run/sshd /run/nagios
chown nagios:nagios /run/nagios 2>/dev/null || true

# Apply the catalog on boot. The controller can re-run this at any time to
# demonstrate drift remediation (puppet apply is idempotent).
/opt/puppetlabs/bin/puppet apply \
  --modulepath=/etc/puppetlabs/code/modules \
  --detailed-exitcodes \
  /etc/puppetlabs/code/manifests/site.pp >> /var/log/puppet-boot.log 2>&1 || true

# Make sure the daemons are up even if the catalog could not start them.
service ssh start >/dev/null 2>&1 || true
service nagios-nrpe-server start >/dev/null 2>&1 || true
service nginx start >/dev/null 2>&1 || true

exec tail -F /var/log/nginx/access.log /var/log/nginx/error.log 2>/dev/null || sleep infinity
