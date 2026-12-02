# Class: nrpe_monitoring
# Installs and configures Nagios Remote Plugin Executor (NRPE)
class nrpe_monitoring (
  # Local lab: accept probes from the Nagios container on the Docker network.
  $allowed_hosts = '127.0.0.1,::1,10.100.2.50,172.16.0.0/12,0.0.0.0/0'
) {
  package { ['nagios-nrpe-server', 'monitoring-plugins-basic', 'monitoring-plugins-standard']:
    ensure => installed,
  }

  file { '/etc/nagios/nrpe.cfg':
    ensure  => file,
    content => template('nrpe_monitoring/nrpe.cfg.erb'),
    owner   => 'root',
    group   => 'root',
    mode    => '0644',
    notify  => Service['nagios-nrpe-server'],
    require => Package['nagios-nrpe-server'],
  }

  service { 'nagios-nrpe-server':
    ensure => running,
    enable => true,
  }
}

