FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

# Puppet 8 agent + the services the catalog manages (nginx, sshd, NRPE)
RUN apt-get update \
 && apt-get install -y --no-install-recommends wget ca-certificates \
 && wget -q https://apt.puppet.com/puppet8-release-noble.deb -O /tmp/puppet8.deb \
 && dpkg -i /tmp/puppet8.deb \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      puppet-agent \
      nginx \
      openssh-server \
      nagios-nrpe-server \
      monitoring-plugins-basic \
      monitoring-plugins-standard \
      procps \
      curl \
 && rm -f /tmp/puppet8.deb \
 && rm -rf /var/lib/apt/lists/*

COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

EXPOSE 22 80 5666

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
